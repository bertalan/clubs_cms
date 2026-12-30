from django.db import migrations


class Migration(migrations.Migration):
    """The captcha of the contact page was never checked. The form has its own limits."""

    dependencies = [
        ("website", "0037_sentnewsletter_news_key"),
    ]

    operations = [
        migrations.RemoveField(model_name="contactpage", name="captcha_enabled"),
        migrations.RemoveField(model_name="contactpage", name="captcha_provider"),
        migrations.RemoveField(model_name="contactpage", name="captcha_secret_key"),
        migrations.RemoveField(model_name="contactpage", name="captcha_site_key"),
    ]
