from django.db import migrations


def crear_trigger(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("""
            CREATE FUNCTION gestion_impedir_cambio_auditoria() RETURNS trigger AS $$
            BEGIN
                RAISE EXCEPTION 'La auditoría es de solo inserción';
            END;
            $$ LANGUAGE plpgsql;
        """)
        schema_editor.execute("""
            CREATE TRIGGER auditoria_solo_insercion
            BEFORE UPDATE OR DELETE ON gestion_auditoria
            FOR EACH ROW EXECUTE FUNCTION gestion_impedir_cambio_auditoria();
        """)


def quitar_trigger(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute("DROP TRIGGER IF EXISTS auditoria_solo_insercion ON gestion_auditoria")
        schema_editor.execute("DROP FUNCTION IF EXISTS gestion_impedir_cambio_auditoria()")


class Migration(migrations.Migration):
    dependencies = [("gestion", "0001_initial")]
    operations = [migrations.RunPython(crear_trigger, quitar_trigger)]
