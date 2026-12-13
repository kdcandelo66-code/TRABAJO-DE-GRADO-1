import os
import subprocess
import sys
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import skipUnless
from unittest.mock import patch

import psycopg
from django.db import DatabaseError, close_old_connections, connection, transaction
from django.test import RequestFactory
from django.test import TransactionTestCase
from psycopg import sql

import respaldo
import configurar_postgres
from .models import Auditoria, Mapa, MedidaMapa, Usuario, VersionMapa
from .servicios import publicar_version


@skipUnless(os.environ.get("TEST_INTEGRACION_PG") == "1", "Requiere PostgreSQL aislado y permisos para crear bases de prueba")
class PruebasRespaldoPostgres(TransactionTestCase):
    def test_creacion_base_rol_y_migraciones_con_privilegios_limitados(self):
        identificador = uuid.uuid4().hex[:12]
        base = "base_prueba_" + identificador
        rol = "rol_prueba_" + identificador
        administrador = os.environ["BD_USUARIO"]
        variables = {"BD_NOMBRE": base, "BD_USUARIO": rol}
        creada = False
        try:
            with patch.dict(os.environ, variables), patch("builtins.input", return_value=administrador), patch("getpass.getpass", side_effect=["", "ContraseñaPrueba123", "ContraseñaPrueba123"]):
                configurar_postgres.main()
            creada = True
            with psycopg.connect(dbname=base, user=rol, password="ContraseñaPrueba123", host=os.environ["BD_SERVIDOR"], port=os.environ["BD_PUERTO"]) as cn:
                with cn.cursor() as cursor:
                    cursor.execute("SELECT rolsuper, rolcreatedb, rolcreaterole FROM pg_roles WHERE rolname=%s", [rol])
                    self.assertEqual(cursor.fetchone(), (False, False, False))
            entorno = {**os.environ, **variables, "BD_CLAVE": "ContraseñaPrueba123"}
            resultado = subprocess.run([sys.executable, "manage.py", "migrate", "--noinput"], cwd=Path(__file__).resolve().parent.parent, env=entorno, capture_output=True, text=True)
            self.assertEqual(resultado.returncode, 0, resultado.stderr)
        finally:
            if creada:
                with psycopg.connect(dbname="postgres", user=os.environ["BD_USUARIO"], host=os.environ["BD_SERVIDOR"], port=os.environ["BD_PUERTO"], autocommit=True) as admin:
                    with admin.cursor() as cursor:
                        cursor.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(base)))
                        cursor.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(rol)))

    def test_auditoria_no_permite_actualizacion_ni_borrado(self):
        usuario = Usuario.objects.create_user(username="calidad", password="Seguridad123", nombre_completo="Calidad", rol=Usuario.CALIDAD)
        evento = Auditoria.objects.create(usuario=usuario, accion="CREAR_MAPA", entidad="mapa")
        for operacion in ("UPDATE gestion_auditoria SET accion='OTRA' WHERE id=%s", "DELETE FROM gestion_auditoria WHERE id=%s"):
            with self.assertRaises(DatabaseError), transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute(operacion, [evento.pk])
        self.assertEqual(Auditoria.objects.get(pk=evento.pk).accion, "CREAR_MAPA")

    def test_publicaciones_concurrentes_mantienen_una_version(self):
        usuario = Usuario.objects.create_user(username="calidad", password="Seguridad123", nombre_completo="Calidad", rol=Usuario.CALIDAD)
        mapa = Mapa.objects.create(codigo="M1", referencia_producto="Prueba")
        versiones = []
        for numero in (1, 2):
            version = VersionMapa.objects.create(mapa=mapa, numero=numero, archivo_pdf="mapas/prueba.pdf", hash_sha256="a"*64, pestana_mm=10, motivo_cambio="Motivo prueba", usuario=usuario)
            for bloque in ("TAPA", "BASE"):
                MedidaMapa.objects.create(version=version, bloque=bloque, largo_mm=100, ancho_mm=80, alto_mm=10, cantidad=1)
            versiones.append(version.pk)

        def publicar(pk):
            close_old_connections()
            try:
                request = RequestFactory().post("/")
                request.user = usuario
                publicar_version(request, pk)
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as ejecutor:
            list(ejecutor.map(publicar, versiones))
        self.assertEqual(mapa.versiones.filter(estado="VIGENTE").count(), 1)
        self.assertEqual(mapa.versiones.filter(estado="OBSOLETA").count(), 1)
        self.assertEqual(Auditoria.objects.filter(accion="PUBLICAR_VERSION").count(), 2)

    def test_respaldo_cifrado_restauracion_y_rechazos(self):
        Usuario.objects.create_user(username="usuario_prueba", password="Seguridad123", nombre_completo="Prueba", rol=Usuario.EMPAQUE)
        nombre_origen = connection.settings_dict["NAME"]
        nombre_destino = "restauracion_prueba_" + uuid.uuid4().hex[:12]
        admin = psycopg.connect(dbname="postgres", user=os.environ["BD_USUARIO"], host=os.environ["BD_SERVIDOR"], port=os.environ["BD_PUERTO"], autocommit=True)
        creada = False
        try:
            with admin.cursor() as cursor:
                cursor.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(nombre_destino)))
                creada = True
            with tempfile.TemporaryDirectory() as carpeta:
                raiz = Path(carpeta)
                privada, publica = raiz / "privada.pem", raiz / "publica.pem"
                documentos = raiz / "originales"
                documentos.mkdir()
                (documentos / "mapa.pdf").write_bytes(b"contenido documental de prueba")
                respaldo.generar_claves(publica, privada, b"Clave-de-prueba-123")
                with patch.dict(os.environ, {"BD_NOMBRE": nombre_origen}):
                    archivo = respaldo.crear_respaldo(publica, raiz / "copias", documentos)
                self.assertNotIn(b"contenido documental de prueba", archivo.read_bytes())
                alterado = bytearray(archivo.read_bytes())
                alterado[-20] ^= 1
                corrupto = raiz / "alterado.enc"
                corrupto.write_bytes(alterado)
                with tempfile.TemporaryFile() as salida:
                    with self.assertRaisesMessage(ValueError, "no pudo autenticarse"):
                        respaldo.descifrar(corrupto, privada, b"Clave-de-prueba-123", salida)
                with patch.dict(os.environ, {"BD_NOMBRE": nombre_destino}):
                    restaurados = raiz / "restaurados"
                    respaldo.restaurar(archivo, privada, b"Clave-de-prueba-123", restaurados)
                    self.assertEqual((restaurados / "mapa.pdf").read_bytes(), b"contenido documental de prueba")
                    with psycopg.connect(dbname=nombre_destino, user=os.environ["BD_USUARIO"], host=os.environ["BD_SERVIDOR"], port=os.environ["BD_PUERTO"]) as restaurada:
                        with restaurada.cursor() as cursor:
                            cursor.execute("SELECT COUNT(*) FROM gestion_usuario WHERE username = %s", ("usuario_prueba",))
                            self.assertEqual(cursor.fetchone()[0], 1)
                    with self.assertRaisesMessage(ValueError, "no está vacía"):
                        respaldo.restaurar(archivo, privada, b"Clave-de-prueba-123", raiz / "otra")
        finally:
            if creada:
                with admin.cursor() as cursor:
                    cursor.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(nombre_destino)))
            admin.close()
