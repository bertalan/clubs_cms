"""
The box "newsletter" of the account was a note that no newsletter read. The subscription of
the address takes its place, and nobody is subscribed because of the note.

Going back makes the column again, with the box empty for everybody: the notes are lost.
"""

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("members", "0020_open_requests_and_calendar"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="clubuser",
            name="newsletter",
        ),
    ]
