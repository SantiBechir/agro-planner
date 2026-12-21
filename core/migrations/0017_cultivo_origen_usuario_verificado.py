from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("core", "0016_arrendamientos_pendientes")]

    operations = [
        migrations.AddField(
            model_name="cultivo",
            name="origen_usuario_verificado",
            field=models.BooleanField(
                default=False,
                help_text=(
                    "Marcar solo si se comprobó que este cultivo fue agregado por un usuario "
                    "y no tiene creador registrado. Esto permite solicitar su eliminación."
                ),
                verbose_name="Origen de usuario verificado",
            ),
        ),
    ]
