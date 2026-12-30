"""The secrets shared with the partner clubs, encrypted."""

import apps.core.secret_field
import apps.federation.utils
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('federation', '0011_approval_after_a_change'),
    ]

    operations = [
        migrations.AlterField(
            model_name='federatedclub',
            name='inbound_secret',
            field=apps.core.secret_field.SecretField(context='apps.federation.partners', default=apps.federation.utils.generate_secret_key, editable=False, max_length=128, verbose_name='Access secret we issued'),
        ),
        migrations.AlterField(
            model_name='federatedclub',
            name='outbound_secret',
            field=apps.core.secret_field.SecretField(blank=True, context='apps.federation.partners', help_text="Starts with sk_. Sent by the partner together with the key, ideally over a different channel (phone, encrypted message). Until both values are filled in, we cannot read the partner's events.", max_length=128, verbose_name="Partner's access secret"),
        ),
        apps.core.secret_field.encrypt_saved_secrets("federation", "FederatedClub"),
    ]
