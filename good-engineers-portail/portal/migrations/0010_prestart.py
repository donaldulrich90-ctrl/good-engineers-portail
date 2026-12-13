from django.db import migrations, models


class Migration(migrations.Migration):
    """Module Prestart : case du module, identifiant côté Prestart, forfait
    (engins, téléphones, sites), fin d'abonnement, et prix unitaires des tarifs."""

    dependencies = [
        ("portal", "0009_partageposte"),
    ]

    operations = [
        migrations.AddField(
            model_name="entreprise",
            name="module_prestart",
            field=models.BooleanField(default=False, verbose_name="module Prestart"),
        ),
        migrations.AddField(
            model_name="entreprise",
            name="prestart_tenant_id",
            field=models.CharField(blank=True, default="", help_text="L'identifiant de l'entreprise dans le Prestart (créé automatiquement).", max_length=64, verbose_name="entreprise côté Prestart"),
        ),
        migrations.AddField(
            model_name="entreprise",
            name="prestart_max_engins",
            field=models.PositiveIntegerField(default=0, verbose_name="Prestart : engins"),
        ),
        migrations.AddField(
            model_name="entreprise",
            name="prestart_max_telephones",
            field=models.PositiveIntegerField(default=0, verbose_name="Prestart : téléphones"),
        ),
        migrations.AddField(
            model_name="entreprise",
            name="prestart_max_sites",
            field=models.PositiveIntegerField(default=0, verbose_name="Prestart : sites"),
        ),
        migrations.AddField(
            model_name="entreprise",
            name="prestart_fin",
            field=models.DateField(blank=True, null=True, verbose_name="Prestart : fin de l'abonnement"),
        ),
        migrations.AlterField(
            model_name="moduletarif",
            name="code",
            field=models.CharField(choices=[("forage", "Forage"), ("mine", "Mine"), ("prestart", "Prestart")], max_length=20, unique=True, verbose_name="module"),
        ),
        migrations.AddField(
            model_name="moduletarif",
            name="prix_par_engin",
            field=models.DecimalField(decimal_places=0, default=0, max_digits=14, verbose_name="prix par engin"),
        ),
        migrations.AddField(
            model_name="moduletarif",
            name="prix_par_telephone",
            field=models.DecimalField(decimal_places=0, default=0, max_digits=14, verbose_name="prix par téléphone"),
        ),
        migrations.AddField(
            model_name="moduletarif",
            name="prix_par_site",
            field=models.DecimalField(decimal_places=0, default=0, max_digits=14, verbose_name="prix par site"),
        ),
    ]
