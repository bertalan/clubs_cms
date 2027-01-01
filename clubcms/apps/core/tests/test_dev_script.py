"""
scripts/dev.sh gives one set of commands for Docker and Apple `container`.

The scripts are copied to a folder with a space in its name and find fake
`docker` and `container` programs in the PATH, which write down their arguments.
"""

import os
import re
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest
from django.conf import settings

BASE_DIR = Path(settings.BASE_DIR)
COPIED = [
    "Dockerfile",
    "docker-compose.yml",
    "entrypoint.sh",
    "requirements.txt",
    "requirements.lock",
    "requirements-dev.txt",
    "requirements-dev.lock",
    "scripts/apple-container.sh",
    "scripts/ci.sh",
    "scripts/dev.sh",
    "vulnerability-exceptions.txt",
]

# One call per line, the arguments between brackets. Each line is written in one go,
# or two programs that start together mix theirs.
RECORD = """#!/bin/bash
printf -v line ' [%s]' "$@"
echo "${0##*/}$line" >> "$CALLS"
"""

FAKES = {
    "docker": RECORD + """
case "$*" in
    info) exit "${DOCKER_INFO:-0}" ;;
    "compose version") exit "${DOCKER_COMPOSE:-0}" ;;
    *" ps -aq") [ -z "$DOCKER_SITE" ] || echo 0123456789ab ;;
    *" ps -q --status running web") [ -n "$WEB_STOPPED" ] || echo 0123456789ab ;;
    *" port web 8888") echo "0.0.0.0:${CLUBCMS_PORT:-8888}" ;;
    *" exec "* | "run "*) [ -t 0 ] || cat; exit "${INNER:-0}" ;;
esac
""",
    "container": RECORD + """
case "$*" in
    "system status") exit "${APPLE_STATUS:-0}" ;;
    "ls -a")
        echo "ID           IMAGE"
        echo "clubcms-test-one-1  x"
        [ -z "$APPLE_SITE" ] || echo "clubcms-web  x" ;;
    "inspect "*) [ -n "$WEB_STOPPED" ] || echo found ;;
    "exec clubcms-db "*) ;;
    *"--group="*)
        # Ends only when the other groups have started too.
        until [ "$(grep -c -e '--group=' "$CALLS")" -ge "${TOGETHER:-0}" ]; do :; done
        # Like the real one, it does not pass on the signals: only `stop` ends it.
        if [ -n "$NEVER_ENDS" ]; then
            trap '' TERM INT
            name="$*"
            name="${name#*--name }"
            until grep -F "[stop]" "$CALLS" | grep -qF "[${name%% *}]"; do
                command -p sleep 0.1
            done
            echo "stopped ${*: -1}" >>"$CALLS"
            exit 130
        fi
        echo "result of ${*: -1}"
        [ "${*: -1}" != "--group=$BROKEN" ] ;;
    "exec "* | "run --rm "*) [ -t 0 ] || cat; exit "${INNER:-0}" ;;
esac
""",
    "jq": """#!/bin/bash
[ -n "$(cat)" ] || exit 0
case "$*" in
    *ipv4Address*) echo 192.168.64.5/24 ;;
    *state*) echo running ;;
esac
""",
    "uname": '#!/bin/bash\necho "${SYSTEM:-Linux}"\n',
    "shasum": "#!/bin/bash\ncat >/dev/null; echo 0123456789abcdef -\n",
    "git": """#!/bin/bash
case "$*" in
    *rev-parse*) echo "$HOME" ;;
    *ls-files*) printf 'README.md\0' ;;
esac
""",
    "sleep": "#!/bin/bash\n",
    "curl": "#!/bin/bash\n",
    "getconf": '#!/bin/bash\necho "${CORES:-2}"\n',
    "lsof": "#!/bin/bash\nexit 1\n",
}


@pytest.fixture
def dev(tmp_path):
    app = tmp_path / "my club" / "clubcms"
    for name in COPIED:
        target = app / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(BASE_DIR / name, target)
    (app / "deploy").mkdir()
    (tmp_path / "README.md").touch()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "calls"

    def start(*args, engines=("docker", "container"), script="dev.sh", **env):
        for name, body in FAKES.items():
            path = bin_dir / name
            path.unlink(missing_ok=True)
            if name in engines or name not in ("docker", "container"):
                path.write_text(body)
                path.chmod(0o755)
        calls.write_text("")
        return subprocess.Popen(
            ["bash", str(app / "scripts" / script), *args],
            env={
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "HOME": str(tmp_path),
                "CALLS": str(calls),
                **env,
            },
            cwd=tmp_path,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def run(*args, stdin="", **options):
        with start(*args, **options) as process:
            try:
                output, errors = process.communicate(stdin, timeout=60)
            except subprocess.TimeoutExpired:
                process.kill()
                raise
        return subprocess.CompletedProcess(args, process.returncode, output, errors)

    run.start = start
    run.app = app
    run.calls = lambda: calls.read_text().splitlines()
    run.compose = f"docker [compose] [-f] [{app}/docker-compose.yml]"
    return run


def engine(result):
    """The engine that `status` names."""
    assert result.returncode == 0, result.stderr
    return re.search(r"^Engine: (\w+)$", result.stdout, re.M).group(1)


# Which engine


@pytest.mark.parametrize("name", ["docker", "container"])
def test_the_only_installed_engine_is_used(dev, name):
    assert engine(dev("status", engines=[name])) == name


@pytest.mark.parametrize("system", ["Linux", "Darwin"])
def test_an_engine_that_is_not_running_is_skipped(dev, system):
    assert engine(dev("status", DOCKER_INFO="1", SYSTEM=system)) == "container"
    assert engine(dev("status", DOCKER_COMPOSE="1", SYSTEM=system)) == "container"
    assert engine(dev("status", APPLE_STATUS="1", SYSTEM=system)) == "docker"


@pytest.mark.parametrize("system, default", [("Linux", "docker"), ("Darwin", "container")])
def test_with_both_engines_the_one_that_has_the_site_wins(dev, system, default):
    assert engine(dev("status", SYSTEM=system)) == default
    assert engine(dev("status", SYSTEM=system, DOCKER_SITE="1")) == "docker"
    assert engine(dev("status", SYSTEM=system, APPLE_SITE="1")) == "container"
    assert engine(dev("status", SYSTEM=system, DOCKER_SITE="1", APPLE_SITE="1")) == default


@pytest.mark.parametrize("name", ["docker", "container"])
def test_dev_engine_forces_the_choice(dev, name):
    other = {"docker": "APPLE_SITE", "container": "DOCKER_SITE"}[name]
    assert engine(dev("status", DEV_ENGINE=name, **{other: "1"})) == name


def test_a_forced_engine_must_exist(dev):
    result = dev("status", engines=["docker"], DEV_ENGINE="container")
    assert result.returncode == 1
    assert "not installed" in result.stderr

    result = dev("status", DEV_ENGINE="podman")
    assert result.returncode == 1
    assert "DEV_ENGINE" in result.stderr and "podman" in result.stderr
    assert dev.calls() == []


@pytest.mark.parametrize("command", ["up", "status", "test"])
def test_without_an_engine_the_message_says_what_to_install(dev, command):
    result = dev(command, engines=[], SYSTEM="Darwin")
    assert result.returncode == 1
    assert "https://docs.docker.com/" in result.stderr
    assert "https://github.com/apple/container" in result.stderr

    # Apple container exists only for the Mac.
    result = dev(command, engines=[], SYSTEM="Linux")
    assert "https://docs.docker.com/" in result.stderr
    assert "apple" not in result.stderr.lower()


def test_an_engine_that_does_not_answer_is_named(dev):
    result = dev("status", engines=["docker"], DOCKER_INFO="1")
    assert result.returncode == 1
    assert "docker info" in result.stderr

    result = dev("status", engines=["docker"], DOCKER_COMPOSE="1")
    assert result.returncode == 1
    assert "Compose" in result.stderr


def test_up_starts_the_service_of_apple_container(dev):
    result = dev("status", engines=["container"], APPLE_STATUS="1")
    assert result.returncode == 1
    assert "dev.sh up" in result.stderr

    result = dev("up", engines=["container"], APPLE_STATUS="1", SYSTEM="Darwin")
    assert result.returncode == 0, result.stderr
    assert "container [system] [start]" in dev.calls()


def test_only_up_and_status_name_the_engine(dev):
    for name in ["docker", "container"]:
        assert "Engine: " in dev("up", DEV_ENGINE=name).stdout
        for args in [["stop"], ["logs"], ["manage", "check"], ["exec", "ls"], ["test"]]:
            result = dev(*args, DEV_ENGINE=name)
            assert result.returncode == 0, result.stderr
            assert "Engine" not in result.stdout + result.stderr


# The commands


ARGUMENTS = ["a b", "", "*", "$HOME", 'say "hi"', "--flush", "-k", "x and y"]
BRACKETS = " ".join(f"[{argument}]" for argument in ARGUMENTS)


def test_arguments_and_input_reach_the_container_unchanged(dev):
    inner = {
        "docker": f"{dev.compose} [exec] [-T] [web]",
        "container": "container [exec] [-i] [clubcms-web]",
    }
    for name, prefix in inner.items():
        result = dev("manage", "shell", *ARGUMENTS, DEV_ENGINE=name, stdin="print(1)\n")
        assert dev.calls()[-1] == f"{prefix} [python] [manage.py] [shell] {BRACKETS}"
        assert result.stdout == "print(1)\n"

        result = dev("exec", "cat", *ARGUMENTS, DEV_ENGINE=name, stdin="x\n")
        assert dev.calls()[-1] == f"{prefix} [cat] {BRACKETS}"
        assert result.stdout == "x\n"

        dev("test", *ARGUMENTS, DEV_ENGINE=name)
        assert dev.calls()[-1].endswith(f"] {BRACKETS}")


@pytest.mark.parametrize("name", ["docker", "container"])
@pytest.mark.parametrize("args", [["manage", "check"], ["exec", "ls"], ["test"]])
def test_the_exit_code_is_the_one_of_the_command(dev, name, args):
    for code in [0, 1, 5, 42]:
        assert dev(*args, DEV_ENGINE=name, INNER=str(code)).returncode == code


def test_the_other_commands_on_docker(dev):
    for args, call in {
        "stop": "[stop]",
        "status": "[ps] [-a]",
        "logs": "[logs] [-f] [web]",
    }.items():
        assert dev(args, DEV_ENGINE="docker").returncode == 0
        assert dev.calls() == [f"{dev.compose} {call}"]


def test_up_on_docker_waits_for_the_site(dev):
    result = dev("up", DEV_ENGINE="docker", CLUBCMS_PORT="8889")
    assert result.returncode == 0, result.stderr
    assert dev.calls()[0] == f"{dev.compose} [up] [-d] [--build]"
    assert "http://localhost:8889/" in result.stdout

    # The web container has stopped: say so at once, with its log.
    result = dev("up", DEV_ENGINE="docker", INNER="1", WEB_STOPPED="1")
    assert result.returncode == 1
    assert f"{dev.compose} [logs] [--tail] [20] [web]" in dev.calls()
    assert "not responding" in result.stderr


@pytest.mark.parametrize("name", ["docker", "container"])
def test_up_says_to_the_site_where_it_answers(dev, name):
    """The links in the emails start there: see complete_address() and configure_sites."""
    result = dev("up", DEV_ENGINE=name, CLUBCMS_PORT="8889")

    assert result.returncode == 0, result.stderr
    inside = {"docker": f"{dev.compose} [exec] [-T] [web]", "container": "container [exec] [clubcms-web]"}
    command = f"{inside[name]} [python] [manage.py] [configure_sites] [--domain=localhost:8889]"
    assert dev.calls()[-1] == command
    if name == "container":
        [run] = [call for call in dev.calls() if call.startswith("container [run]")]
        assert "[-e] [WAGTAILADMIN_BASE_URL=http://localhost:8889]" in run


def test_the_port_of_docker_compose_can_change():
    compose = (BASE_DIR / "docker-compose.yml").read_text()
    assert '- "${CLUBCMS_PORT:-8888}:8888"' in compose
    assert "- WAGTAILADMIN_BASE_URL=http://localhost:${CLUBCMS_PORT:-8888}\n" in compose


@pytest.mark.parametrize("name", [
    "docker-compose.yml", "docker-compose.prod.yml", "scripts/apple-container.sh",
])
def test_the_database_has_room_for_a_restore(name):
    # A restore takes about 6,600 locks in one transaction. With the default, 64
    # for each of 100 connections, any other work at the same time makes it fail.
    assert "-c max_locks_per_transaction=256" in (BASE_DIR / name).read_text()


@pytest.mark.parametrize("name, option", [
    ("docker-compose.yml", "shm_size: 256mb"),
    ("docker-compose.prod.yml", "shm_size: 256mb"),
    ("scripts/apple-container.sh", "--shm-size 256M"),
])
def test_the_database_has_enough_shared_memory(name, option):
    # Containers get 64 MB. When they are full, PostgreSQL refuses a query with
    # "could not resize shared memory segment".
    assert option in (BASE_DIR / name).read_text()


def test_commands_without_arguments_refuse_them(dev):
    for command in ["up", "stop", "status", "logs"]:
        result = dev(command, "web")
        assert result.returncode == 1
        assert "no arguments" in result.stderr
        assert dev.calls() == []


def test_help_and_mistakes_run_nothing(dev):
    assert dev("--help").returncode == 0
    for args in [[], ["down"], ["exec"]]:
        result = dev(*args)
        assert result.returncode == 1
        assert result.stderr
        assert dev.calls() == []


# The test container


def options(call):
    """The arguments of a `run` call, without what the engines name differently."""
    arguments = re.findall(r"\[([^]]*)\]", call)
    different = {arguments[arguments.index("--network") + 1]}
    different.add(arguments[arguments.index("--entrypoint") + 2])
    return [
        re.sub(r"@[^:]+:", "@host:", re.sub(r"(clubcms(-test-|_))\d+", r"\1N", argument))
        for argument in arguments
        if argument not in different
    ]


def test_tests_run_in_a_container_of_their_own_with_the_same_options(dev):
    dev("test", "apps/core/", DEV_ENGINE="docker")
    on_docker = dev.calls()[-1]
    dev("test", "apps/core/", DEV_ENGINE="container")
    on_apple = dev.calls()[-1]

    assert "[--network] [clubcms_default]" in on_docker
    assert "[clubcms-web] [apps/core/]" in on_docker
    assert "@db:5432/" in on_docker
    assert "[--network] [clubcms-net]" in on_apple
    assert "[clubcms-web:0123456789ab] [apps/core/]" in on_apple
    assert "@192.168.64.5:5432/" in on_apple

    assert options(on_docker) == options(on_apple)
    assert "[run] [--rm]" in on_docker
    assert f"[-v] [{dev.app}:/app]" in on_docker
    assert "[--entrypoint] [pytest]" in on_docker
    # Not the database, the uploads or the static files of the site.
    assert re.search(r"/clubcms_\d+\]", on_docker)
    for folder in ["media", "staticfiles", "fixtures/demo"]:
        assert f"[--tmpfs] [/app/{folder}]" in on_docker


def test_tests_start_the_database_and_leave_the_site_alone(dev):
    dev("test", DEV_ENGINE="docker")
    assert f"{dev.compose} [up] [-d] [--wait] [db]" in dev.calls()
    assert not any("[stop]" in call or "[exec]" in call for call in dev.calls())

    dev("test", DEV_ENGINE="container")
    started = [call for call in dev.calls() if "clubcms-web]" in call]
    assert started == []


def test_the_scripts_never_delete_data():
    scripts = [(BASE_DIR / "scripts" / name).read_text() for name in ("dev.sh", "apple-container.sh")]
    for text in scripts:
        assert not re.search(r"volume (rm|delete|prune)|down\b|dropdb|DROP|--volumes", text)


# ci.sh and the Makefile


def is_test_run(call):
    """Whether it is `dev.sh test`, with a container and a database of its own."""
    return "[run] [--rm]" in call and "[--entrypoint] [pytest]" in call


def test_ci_uses_the_running_site_and_does_not_stop_it(dev):
    for name in ["docker", "container"]:
        result = dev(script="ci.sh", DEV_ENGINE=name)
        assert result.returncode == 0, result.stdout + result.stderr
        assert "CI OK" in result.stdout
        assert not any("[--build]" in call or "[stop]" in call for call in dev.calls())
        assert is_test_run(dev.calls()[-1])
        assert dev.calls()[-1].endswith("[apps/] [-q] [-p] [no:cacheprovider] [--tb=short]")


def test_ci_can_run_one_part(dev):
    """GitHub runs the parts at the same time, the hook runs everything."""
    result = dev("tests", "3/8", script="ci.sh", DEV_ENGINE="docker")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "CI OK" in result.stdout
    assert is_test_run(dev.calls()[-1])
    assert dev.calls()[-1].endswith(
        "[apps/] [-q] [-p] [no:cacheprovider] [--tb=short] [--group=3/8]"
    )
    assert not any("[ruff]" in call or "[manage.py]" in call for call in dev.calls())

    result = dev("checks", script="ci.sh", DEV_ENGINE="docker")
    assert result.returncode == 0, result.stdout + result.stderr
    assert any("[ruff]" in call for call in dev.calls())
    assert any("[pip-audit]" in call for call in dev.calls())
    assert not any("[pytest]" in call for call in dev.calls())


def groups_in(calls):
    return sorted(re.findall(r"--group=(\d+/\d+)", "\n".join(calls)))


def test_ci_runs_all_the_groups_at_the_same_time(dev):
    result = dev(script="ci.sh", DEV_ENGINE="container", CI_JOBS="3", TOGETHER="3")
    assert result.returncode == 0, result.stdout + result.stderr
    assert groups_in(dev.calls()) == ["1/3", "2/3", "3/3"]
    assert all(is_test_run(call) for call in dev.calls() if "--group=" in call)
    for number in "123":
        assert f"result of --group={number}/3" in result.stdout
    assert "CI OK" in result.stdout


@pytest.mark.parametrize("cores, groups", [("1", 0), ("2", 0), ("6", 3), ("64", 8)])
def test_the_number_of_groups_follows_the_computer(dev, cores, groups):
    result = dev(script="ci.sh", DEV_ENGINE="container", CORES=cores)
    assert result.returncode == 0, result.stdout + result.stderr
    assert len(groups_in(dev.calls())) == groups


def test_a_group_that_fails_stops_the_push_and_hides_nothing(dev):
    result = dev(script="ci.sh", DEV_ENGINE="container", CI_JOBS="3", BROKEN="2/3")
    assert result.returncode != 0
    assert "CI OK" not in result.stdout
    assert "Group 2/3 FAILED" in result.stdout
    assert "Group 1/3 FAILED" not in result.stdout
    assert groups_in(dev.calls()) == ["1/3", "2/3", "3/3"]
    assert "result of --group=3/3" in result.stdout


@pytest.mark.parametrize("name", ["SIGINT", "SIGTERM"])
def test_to_stop_ci_stops_its_tests(dev, name):
    with dev.start(
        script="ci.sh", DEV_ENGINE="container", CI_JOBS="2", TOGETHER="2", NEVER_ENDS="1"
    ) as process:
        deadline = time.monotonic() + 30
        while len(groups_in(dev.calls())) < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
        time.sleep(0.3)
        process.send_signal(getattr(signal, name))
        try:
            output, _errors = process.communicate(timeout=30)
        finally:
            process.kill()

    assert process.returncode != 0
    assert "CI OK" not in output
    stopped = [call for call in dev.calls() if call.startswith("stopped")]
    assert sorted(stopped) == ["stopped --group=1/2", "stopped --group=2/2"]


@pytest.mark.parametrize("jobs", ["0", "two", "-1"])
def test_ci_refuses_a_wrong_number_of_groups(dev, jobs):
    result = dev(script="ci.sh", DEV_ENGINE="container", CI_JOBS=jobs)
    assert result.returncode == 1
    assert "CI_JOBS" in result.stderr
    assert dev.calls() == []


@pytest.mark.parametrize("args", [["test"], ["tests"], ["tests", ""], ["checks", "3/8"]])
def test_ci_refuses_what_it_does_not_know(dev, args):
    result = dev(*args, script="ci.sh", DEV_ENGINE="docker")
    assert result.returncode == 1
    assert "Usage" in result.stderr
    assert dev.calls() == []


def test_ci_starts_and_stops_a_site_that_is_not_running(dev):
    # Every command in the container fails, so the first check fails too.
    result = dev(script="ci.sh", DEV_ENGINE="docker", INNER="1", WEB_STOPPED="1")
    assert result.returncode != 0
    assert "CI OK" not in result.stdout
    assert f"{dev.compose} [up] [-d] [--build]" in dev.calls()
    assert dev.calls()[-1] == f"{dev.compose} [stop]"


def test_the_makefile_works_with_both_engines():
    makefile = (BASE_DIR / "Makefile").read_text()
    assert "docker" not in makefile
    assert "bash scripts/dev.sh" in makefile
