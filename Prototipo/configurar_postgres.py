"""Crea exclusivamente una base y un rol nuevos; no modifica objetos existentes."""
import getpass
import os
import sys

import psycopg
from psycopg import sql


def main():
    nombre = os.environ.get("BD_NOMBRE", "producapp")
    usuario = os.environ.get("BD_USUARIO", "producapp")
    if not nombre or not usuario or nombre == "postgres" or usuario == "postgres":
        raise ValueError("Indique una base y un usuario exclusivos, distintos de postgres.")
    administrador = input("Usuario administrador de PostgreSQL [postgres]: ").strip() or "postgres"
    clave_admin = getpass.getpass("Contraseña del administrador de PostgreSQL: ")
    clave_usuario = getpass.getpass("Contraseña para el nuevo usuario de ProducApp: ")
    if len(clave_usuario) < 12:
        raise ValueError("La contraseña de la base debe tener al menos 12 caracteres.")
    if clave_usuario != getpass.getpass("Confirme la contraseña del nuevo usuario: "):
        raise ValueError("Las contraseñas no coinciden.")
    with psycopg.connect(
        dbname="postgres", user=administrador, password=clave_admin,
        host=os.environ.get("BD_SERVIDOR", "localhost"),
        port=os.environ.get("BD_PUERTO", "5432"), autocommit=True,
    ) as conexion:
        with conexion.cursor() as cursor:
            cursor.execute("SELECT EXISTS(SELECT 1 FROM pg_roles WHERE rolname=%s), EXISTS(SELECT 1 FROM pg_database WHERE datname=%s)", (usuario, nombre))
            rol_existe, base_existe = cursor.fetchone()
            if rol_existe or base_existe:
                raise ValueError("La base o el rol ya existen. No se modificarán; elija nombres exclusivos.")
            cursor.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION").format(sql.Identifier(usuario), sql.Literal(clave_usuario)))
            try:
                cursor.execute(sql.SQL("CREATE DATABASE {} OWNER {}").format(sql.Identifier(nombre), sql.Identifier(usuario)))
            except psycopg.Error as error:
                raise RuntimeError(f"No se creó la base; el rol nuevo '{usuario}' permanece y debe revisarse manualmente.") from error
            cursor.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(sql.Identifier(nombre)))
    print("Base y usuario creados. Configure BD_CLAVE en la sesión antes de ejecutar migrate.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, psycopg.Error) as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)
