"""
The site no longer keeps the tax code, the identity document and the date of birth.

It runs backwards, but the values are lost: the fields come back empty. Only a backup
made before still has them.
"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('members', '0013_directory_help_text'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='clubuser',
            name='birth_date',
        ),
        migrations.RemoveField(
            model_name='clubuser',
            name='document_expiry',
        ),
        migrations.RemoveField(
            model_name='clubuser',
            name='document_number',
        ),
        migrations.RemoveField(
            model_name='clubuser',
            name='document_type',
        ),
        migrations.RemoveField(
            model_name='clubuser',
            name='fiscal_code',
        ),
        migrations.AlterField(
            model_name='clubuser',
            name='products',
            field=models.ManyToManyField(blank=True, help_text='Products grant uploads, event registration and discounts. A member with no products has no restrictions and no discount.', related_name='members', to='website.product', verbose_name='Products'),
        ),
    ]
