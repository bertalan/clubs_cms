"""
Nothing about the members of another club stays on this site.

The tables go away with their rows: the cards of helpers copied from the partners, the
people of the partners with access to ours, their requests and the contacts they unlocked.
The names that the log of the admin and the notifications repeat go away too.

It runs backwards, but the rows do not come back. The requests of the open form have no
helper, and the older version cannot hold them: going back deletes them.
"""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

GONE = ["contactunlock", "federatedaidaccess", "federatedaidaccessrequest", "federatedhelper"]


def delete_the_traces(apps, schema_editor):
    ContentType = apps.get_model("contenttypes", "ContentType")
    AdminLog = apps.get_model("admin", "LogEntry")
    WagtailLog = apps.get_model("wagtailcore", "ModelLogEntry")
    NotificationQueue = apps.get_model("notifications", "NotificationQueue")

    ours = ContentType.objects.filter(app_label="mutual_aid")
    gone = ours.filter(model__in=GONE)
    AdminLog.objects.filter(content_type__in=gone).delete()
    WagtailLog.objects.filter(content_type__in=gone).delete()
    gone.delete()  # with their permissions

    # The name of a request was the name of the person who asked.
    requests = ours.filter(model="aidrequest")
    AdminLog.objects.filter(content_type__in=requests).update(object_repr="Aid Request")
    WagtailLog.objects.filter(content_type__in=requests).update(label="Aid Request")

    # "{name} from {club} asks for access": the only ones that led to the admin.
    NotificationQueue.objects.filter(
        notification_type__in=["aid_request", "mutual_aid_access_request"], url="/admin/"
    ).delete()


def delete_the_open_requests(apps, schema_editor):
    apps.get_model("mutual_aid", "AidRequest").objects.filter(helper=None).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('admin', '0003_logentry_add_action_flag_choices'),
        ('contenttypes', '0002_remove_content_type_name'),
        ('mutual_aid', '0003_alter_aidprivacysettings_show_bio_on_aid_and_more'),
        ('notifications', '0010_staff_tasks'),
        ('wagtailcore', '0094_alter_page_locale'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AlterUniqueTogether(
            name='federatedaidaccess',
            unique_together=None,
        ),
        migrations.RemoveField(
            model_name='federatedaidaccess',
            name='approved_by',
        ),
        migrations.RemoveField(
            model_name='federatedaidaccess',
            name='source_club',
        ),
        migrations.RemoveField(
            model_name='aidrequest',
            name='federation_access',
        ),
        migrations.RemoveField(
            model_name='federatedaidaccessrequest',
            name='federated_access',
        ),
        migrations.RemoveField(
            model_name='federatedaidaccessrequest',
            name='reviewed_by',
        ),
        migrations.AlterUniqueTogether(
            name='federatedhelper',
            unique_together=None,
        ),
        migrations.RemoveField(
            model_name='federatedhelper',
            name='source_club',
        ),
        migrations.RemoveField(
            model_name='aidrequest',
            name='is_from_federation',
        ),
        migrations.AddField(
            model_name='aidrequest',
            name='area',
            field=models.CharField(blank=True, help_text='Chosen in the open form. The members who help there received an email.', max_length=100, verbose_name='Area'),
        ),
        migrations.AlterField(
            model_name='aidrequest',
            name='helper',
            field=models.ForeignKey(blank=True, help_text='Empty when the request comes from the open form: it goes to an area.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='aid_requests_received', to=settings.AUTH_USER_MODEL, verbose_name='Helper'),
        ),
        migrations.AlterField(
            model_name='mutualaidpage',
            name='enable_federation',
            field=models.BooleanField(default=False, help_text='If on, this page says in which areas the members of the approved and active partner clubs can help, with a button that opens their site. No name and no contact arrives here.', verbose_name='Show where partner clubs can help'),
        ),
        migrations.DeleteModel(
            name='ContactUnlock',
        ),
        migrations.DeleteModel(
            name='FederatedAidAccess',
        ),
        migrations.DeleteModel(
            name='FederatedAidAccessRequest',
        ),
        migrations.DeleteModel(
            name='FederatedHelper',
        ),
        migrations.RunPython(delete_the_traces, delete_the_open_requests),
    ]
