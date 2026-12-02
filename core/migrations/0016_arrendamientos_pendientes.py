from django.db import migrations

from core.services.arrendamientos import completar_arrendamientos


def completar_lotes_existentes(apps, schema_editor):
    lotes = apps.get_model("core", "Lote").objects.using(schema_editor.connection.alias)
    completar_arrendamientos(lotes.all(), modelos=apps)


class Migration(migrations.Migration):
    dependencies = [("core", "0015_costos_de_referencia")]
    operations = [migrations.RunPython(completar_lotes_existentes, migrations.RunPython.noop)]
