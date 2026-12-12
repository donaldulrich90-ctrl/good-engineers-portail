from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("portal", "0008_facturation"),
    ]

    operations = [
        migrations.CreateModel(
            name="PartagePoste",
            fields=[
                ("id", models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("code", models.CharField(max_length=20, unique=True, verbose_name="code de partage")),
                ("actif", models.BooleanField(default=True, verbose_name="actif")),
                ("cree_le", models.DateTimeField(auto_now_add=True, verbose_name="créé le")),
                ("accepte_le", models.DateTimeField(blank=True, null=True, verbose_name="accepté le")),
                ("foreur", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="partages_donnes", to="portal.entreprise")),
                ("mine", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="partages_recus", to="portal.entreprise")),
            ],
            options={
                "verbose_name": "partage d'avancement du poste",
                "verbose_name_plural": "partages d'avancement du poste",
                "ordering": ["-cree_le"],
            },
        ),
    ]
