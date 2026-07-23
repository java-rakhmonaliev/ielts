"""Map pictures cover a span of questions, not a single one.

Written by hand rather than via makemigrations so existing rows keep their
values: the old integer becomes the string form of the same number, which
parse_question_range() reads back identically. A picture entered as 15 for a
Q15-20 map still attaches to exactly the same block afterwards.

question_number gains a default before it is dropped purely so the reverse
direction can re-add it — without one, rolling back with rows present fails on
the NOT NULL constraint.
"""

from django.db import migrations, models


def number_to_range(apps, schema_editor):
    Model = apps.get_model("listening", "ListeningMapImage")
    for row in Model.objects.all():
        row.question_range = str(row.question_number)
        row.save(update_fields=["question_range"])


def range_to_number(apps, schema_editor):
    Model = apps.get_model("listening", "ListeningMapImage")
    for row in Model.objects.all():
        first = "".join(ch for ch in row.question_range.split("-")[0] if ch.isdigit())
        row.question_number = int(first or 0)
        row.save(update_fields=["question_number"])


class Migration(migrations.Migration):
    dependencies = [("listening", "0003_listeningtest_answer_key_file")]

    operations = [
        # Drop the constraint first: it names a column this migration removes.
        migrations.AlterUniqueTogether(name="listeningmapimage", unique_together=set()),
        # Give the old column a default so the reverse AddField is valid.
        migrations.AlterField(
            model_name="listeningmapimage",
            name="question_number",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="listeningmapimage",
            name="question_range",
            field=models.CharField(
                default="",
                max_length=20,
                verbose_name="Question(s)",
                help_text='Which questions this picture covers — a range like "15-20", '
                          'or a single number like "15".',
            ),
            preserve_default=False,
        ),
        migrations.RunPython(number_to_range, range_to_number),
        migrations.RemoveField(model_name="listeningmapimage", name="question_number"),
        migrations.AlterModelOptions(name="listeningmapimage", options={"ordering": ["id"]}),
        migrations.AlterUniqueTogether(
            name="listeningmapimage", unique_together={("test", "question_range")}
        ),
    ]
