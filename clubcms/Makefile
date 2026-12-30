# Short names for scripts/dev.sh, which works with Docker and Apple container.
DEV := bash scripts/dev.sh

.PHONY: up stop down status logs shell migrate test ci superuser collectstatic demo \
	makemessages compilemessages

up:
	$(DEV) up

stop down:
	$(DEV) stop

status:
	$(DEV) status

logs:
	$(DEV) logs

shell:
	$(DEV) manage shell

migrate:
	$(DEV) manage migrate

test:
	$(DEV) test

ci:
	bash scripts/ci.sh

superuser:
	$(DEV) manage createsuperuser

collectstatic:
	$(DEV) manage collectstatic --noinput

# Replaces the content of the site. "make demo" only lists it, "make demo APPLY=1" does it.
demo:
	$(DEV) manage build_demo_db
	$(DEV) manage load_demo --lang en --primary --flush $(if $(APPLY),--apply)
	$(if $(APPLY),$(DEV) manage load_demo --lang it --apply)
	$(if $(APPLY),$(DEV) manage collectstatic --noinput)

makemessages:
	$(DEV) manage makemessages -l it -l en -l de -l fr -l es

compilemessages:
	$(DEV) manage compilemessages --ignore=.venv
