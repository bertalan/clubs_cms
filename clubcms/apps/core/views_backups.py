"""The admin page of the backups. Only for superusers: a copy holds the data of everybody."""

from django.conf import settings as site_settings
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django.urls import reverse_lazy
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.cache import never_cache
from django.views.generic import FormView, TemplateView, View

from wagtail.admin import messages
from wagtail.admin.views.generic.base import WagtailAdminTemplateMixin
from wagtail.log_actions import log

from apps.core.backups import alerts, engine, former, installation, jobs, places, recovery_key
from apps.core.backups.forms import BackupSettingsForm, ConfirmKeyForm, EndPauseForm
from apps.core.backups.models import BackupRun, BackupSettings, Destination
from apps.core.backups.problems import BackupError, Problem
from apps.core.secret_field import Secret, is_unreadable

INDEX = "backups"
KEY_ACTION = "backups.recovery_key"
END_PAUSE_ACTION = "backups.end_pause"
DELETE_FORMER_ACTION = "backups.delete_former"
ROWS = 15


def _below_the_index(view):
    return [
        *view.breadcrumbs_items,
        {"url": reverse_lazy(INDEX), "label": gettext_lazy("Backups")},
        {"url": "", "label": view.page_title},
    ]


class ForSuperusers:
    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_superuser:
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)


class BackupsView(ForSuperusers, WagtailAdminTemplateMixin, FormView):
    template_name = "core/admin/backups.html"
    page_title = gettext_lazy("Backups")
    header_icon = "download"
    form_class = BackupSettingsForm
    success_url = reverse_lazy(INDEX)

    def get_breadcrumbs_items(self):
        return [*self.breadcrumbs_items, {"url": "", "label": self.page_title}]

    def get_form_kwargs(self):
        return {
            **super().get_form_kwargs(),
            "instance": BackupSettings.load(),
            "testing": "test" in self.request.POST,
        }

    def form_valid(self, form):
        before = places.place_of(BackupSettings.load())
        settings = form.save()
        log(instance=settings, action="wagtail.edit", user=self.request.user)
        messages.success(self.request, _("The settings are saved."))
        if places.place_of(settings) != before and _other_places(settings).exists():
            messages.warning(
                self.request,
                _("The copies already made stay where they are. The list below says where."),
            )
        if form.testing:
            self._test(settings)
        return super().form_valid(form)

    def _test(self, settings):
        cloud = settings.destination == Destination.S3 or settings.s3_bucket
        try:
            if cloud:
                # Somebody is waiting for the page: one attempt, and not for long.
                places.s3(settings, timeout=5, waits=()).test()
            else:
                places.local_store().destination.test()
        except BackupError as error:
            text = _("The test did not work.") + f" {error.problem.label}"
            if error.problem == Problem.REGION and error.detail:
                text += " " + _("The service says: %(region)s.") % {"region": error.detail}
            messages.error(self.request, text)
        else:
            messages.success(
                self.request,
                _("The test worked: the site can write, list, read and delete files there."),
            )

    def form_invalid(self, form):
        first = next(name for name in form.fields if name in form.errors)
        form.fields[first].widget.attrs["autofocus"] = True
        return super().form_invalid(form)

    def get_context_data(self, **kwargs):
        # Not the row of the form, which holds what somebody has typed.
        settings = BackupSettings.load()
        jobs.close_interrupted(settings)
        latest = BackupRun.objects.select_related("user")[:ROWS]
        return super().get_context_data(
            backup_settings=settings,
            is_local=settings.destination == Destination.LOCAL,
            is_off=settings.frequency == BackupSettings.Frequency.OFF,
            active=BackupRun.objects.filter(state__in=BackupRun.ACTIVE).first(),
            last_good=alerts.last_good_copy(settings),
            last_run=BackupRun.objects.exclude(state__in=BackupRun.ACTIVE).first(),
            is_overdue=alerts.is_overdue(settings),
            is_paused=installation.is_paused(),
            out_of_reach=installation.is_out_of_reach() and Problem.OWNER.label,
            this_installation=places.place_of(settings)["installation"],
            worker_is_silent=alerts.worker_is_silent(),
            other_places=_other_places(settings).count(),
            formers=former.listed(),
            unreadable=is_unreadable(settings.s3_secret) or is_unreadable(settings.recovery_key),
            key_name=places.place_of(settings)["key_name"] or _name_of(settings),
            free_space=places.folders_of_this_server()[0].free_space(),
            runs=latest,
            **kwargs,
        )


def _name_of(settings):
    try:
        key = places.saved_key(settings)
    except (BackupError, recovery_key.NotAKey):
        return ""
    return recovery_key.name_of(key) if key else ""


def _other_places(settings):
    """Without the old ones on this server, which have a list of their own."""
    here = places.place_of(settings)
    if not here["installation"]:
        return BackupRun.objects.none()  # the site cannot tell now
    runs = BackupRun.objects.filter(state=BackupRun.State.DONE, deleted_at=None)
    return _not_former(runs).exclude(**here)


def _not_former(runs):
    names = [found.installation for found in former.listed()]
    return runs.exclude(destination=Destination.LOCAL, installation__in=names)


class StartBackupView(ForSuperusers, View):
    def post(self, request):
        try:
            jobs.start(request.user)
        except jobs.AlreadyRunning:
            messages.error(request, _("A copy is already waiting or at work."))
        except jobs.Paused:
            messages.error(
                request,
                _(
                    "This site comes from a copy: it makes no copies until you say that it is the "
                    "real one."
                ),
            )
        except BackupError as error:
            messages.error(request, error.problem.label)
        return redirect(INDEX)


class EndPauseView(ForSuperusers, WagtailAdminTemplateMixin, FormView):
    """The question after a restore. A test must not go on with the copies of the real site."""

    template_name = "core/admin/backup_end_pause.html"
    page_title = gettext_lazy("Is this the real site?")
    header_icon = "help"
    form_class = EndPauseForm
    success_url = reverse_lazy(INDEX)

    def get_breadcrumbs_items(self):
        return _below_the_index(self)

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_superuser and (
            not installation.is_paused() or installation.is_out_of_reach()
        ):
            return redirect(INDEX)
        return super().dispatch(request, *args, **kwargs)

    def form_invalid(self, form):
        form.fields["is_real"].widget.attrs["autofocus"] = True
        return super().form_invalid(form)

    def form_valid(self, form):
        try:
            installation.end_pause()
        except BackupError as error:
            messages.error(self.request, error.problem.label)
            return redirect(INDEX)
        settings = BackupSettings.load()
        # The wait for the next copy begins now.
        settings.active_since = timezone.now()
        settings.save(update_fields=["active_since"])
        log(instance=settings, action=END_PAUSE_ACTION, user=self.request.user)
        messages.success(self.request, _("The site can make copies again."))
        return super().form_valid(form)

    def get_context_data(self, **kwargs):
        settings = BackupSettings.load()
        copies = BackupRun.objects.filter(state=BackupRun.State.DONE, deleted_at=None)
        mine = places.place_of(settings)["installation"]
        elsewhere = _not_former(copies).exclude(installation=mine)
        return super().get_context_data(
            backup_settings=settings,
            is_off=settings.frequency == BackupSettings.Frequency.OFF,
            made_here=copies.filter(installation=mine).exists(),
            made_elsewhere=elsewhere.exists(),
            has_formers=bool(former.listed()),
            folders=sorted({run.folder for run in elsewhere.filter(destination=Destination.S3)}),
            **kwargs,
        )


class DeleteFormerView(ForSuperusers, WagtailAdminTemplateMixin, TemplateView):
    """Copies on this server that the site made with an earlier name: see ``former.py``."""

    template_name = "core/admin/backup_delete_former.html"
    page_title = gettext_lazy("Delete old copies")
    header_icon = "bin"

    def get_breadcrumbs_items(self):
        return _below_the_index(self)

    def get(self, request, name):
        try:
            found = former.find(name)
        except former.NotThere:
            return redirect(INDEX)
        except BackupError as error:
            messages.error(request, error.problem.label)
            return redirect(INDEX)
        has_good_copy = alerts.last_good_copy(BackupSettings.load()) is not None
        return self.render_to_response(
            self.get_context_data(former=found, has_good_copy=has_good_copy)
        )

    def post(self, request, name):
        try:
            with engine.alone() as mine:
                if not mine:
                    messages.error(request, _("A copy is already waiting or at work."))
                    return redirect(INDEX)
                former.delete(name)
        except former.NotThere:
            return redirect(INDEX)
        except BackupError as error:
            messages.error(request, error.problem.label)
            return redirect(INDEX)
        log(
            instance=BackupSettings.load(), action=DELETE_FORMER_ACTION, user=request.user,
            data={"installation": name},
        )
        messages.success(request, _("The old copies are deleted."))
        return redirect(INDEX)


@method_decorator(never_cache, name="dispatch")
class NewKeyView(ForSuperusers, WagtailAdminTemplateMixin, TemplateView):
    """Make a recovery key and show it, this once. The one in use stays until the proof."""

    template_name = "core/admin/backup_key.html"
    page_title = gettext_lazy("Recovery key")
    header_icon = "key"

    def get_breadcrumbs_items(self):
        return _below_the_index(self)

    def get(self, request, *args, **kwargs):
        return redirect(INDEX)

    def post(self, request, *args, **kwargs):
        key = recovery_key.new()
        text = Secret(recovery_key.show(key))
        settings = BackupSettings.load()
        settings.new_recovery_key = text
        settings.save(update_fields=["new_recovery_key"])
        return self.render_to_response(
            self.get_context_data(
                key=text, key_name=recovery_key.name_of(key), form=ConfirmKeyForm(key=text),
                backup_settings=settings, today=timezone.localdate(),
                site_address=site_settings.WAGTAILADMIN_BASE_URL,
            )
        )


class ConfirmKeyView(ForSuperusers, WagtailAdminTemplateMixin, FormView):
    template_name = "core/admin/backup_key_confirm.html"
    page_title = gettext_lazy("Confirm the recovery key")
    header_icon = "key"
    form_class = ConfirmKeyForm
    success_url = reverse_lazy(INDEX)

    def get_breadcrumbs_items(self):
        return _below_the_index(self)

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_superuser and not BackupSettings.load().new_recovery_key:
            messages.error(request, _("There is no new recovery key to confirm."))
            return redirect(INDEX)
        return super().dispatch(request, *args, **kwargs)

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), "key": BackupSettings.load().new_recovery_key}

    def form_invalid(self, form):
        form.fields["ending"].widget.attrs["autofocus"] = True
        return super().form_invalid(form)

    def form_valid(self, form):
        settings = BackupSettings.load()
        replaced = bool(settings.recovery_key) or is_unreadable(settings.recovery_key)
        settings.recovery_key, settings.new_recovery_key = settings.new_recovery_key, ""
        settings.recovery_key_since = timezone.now()
        settings.save(update_fields=["recovery_key", "new_recovery_key", "recovery_key_since"])
        log(instance=settings, action=KEY_ACTION, user=self.request.user)
        text = _("The recovery key is confirmed.")
        if replaced:
            text += " " + _("Keep the earlier one too: it opens the copies made until now.")
        else:
            text += " " + _("Now you can choose the cloud storage.")
        messages.success(self.request, text)
        return super().form_valid(form)
