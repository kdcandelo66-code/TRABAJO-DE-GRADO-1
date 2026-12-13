"""Copia cifrada y restauración en destino nuevo; nunca restaura sobre datos existentes."""
import argparse
import getpass
import os
import re
import secrets
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath

import psycopg
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

MAGIA = b"EMPAQUE1"
PATRON = re.compile(r"^respaldo-empaque-(\d{8}T\d{6})-[0-9a-f]{12}\.enc$")
CARPETA = Path(__file__).resolve().parent.parent / "Respaldo BD Empaque"
DOCUMENTOS = Path(__file__).resolve().parent / "documentos_privados"


def ejecutable(nombre):
    carpeta = os.environ.get("PG_BIN")
    ruta = str(Path(carpeta) / (nombre + (".exe" if os.name == "nt" else ""))) if carpeta else shutil.which(nombre)
    if not ruta or not Path(ruta).is_file():
        raise RuntimeError(f"No se encontró {nombre}. Configure PG_BIN con la carpeta bin de PostgreSQL.")
    return ruta


def conexion():
    if os.environ.get("PRUEBAS_SQLITE") == "1":
        raise ValueError("El respaldo requiere PostgreSQL, no SQLite.")
    return {
        "dbname": os.environ.get("BD_NOMBRE", "producapp"),
        "user": os.environ.get("BD_USUARIO", "producapp"),
        "host": os.environ.get("BD_SERVIDOR", "localhost"),
        "port": os.environ.get("BD_PUERTO", "5432"),
    }


def entorno_pg():
    entorno = os.environ.copy()
    if "BD_CLAVE" in entorno:
        entorno["PGPASSWORD"] = entorno["BD_CLAVE"]
    return entorno


def generar_claves(publica, privada, clave):
    if len(clave) < 12:
        raise ValueError("La contraseña de la clave privada debe tener al menos 12 caracteres.")
    publica, privada = Path(publica), Path(privada)
    if publica.resolve() == privada.resolve():
        raise ValueError("Las rutas de ambas claves deben ser diferentes.")
    llave = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    datos_privados = llave.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.BestAvailableEncryption(clave))
    datos_publicos = llave.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    with privada.open("xb") as archivo:
        archivo.write(datos_privados)
    try:
        with publica.open("xb") as archivo:
            archivo.write(datos_publicos)
    except Exception:
        privada.unlink()
        raise


class Cifrador:
    def __init__(self, salida, cifrador):
        self.salida, self.cifrador, self.posicion = salida, cifrador, 0

    def write(self, datos):
        self.salida.write(self.cifrador.update(datos))
        self.posicion += len(datos)
        return len(datos)

    def tell(self):
        return self.posicion

    def flush(self):
        self.salida.flush()


def crear_respaldo(publica, destino=CARPETA, documentos=DOCUMENTOS):
    llave_publica = serialization.load_pem_public_key(Path(publica).read_bytes())
    if not isinstance(llave_publica, rsa.RSAPublicKey) or llave_publica.key_size < 3072:
        raise ValueError("Se requiere una clave pública RSA de al menos 3072 bits.")
    destino, documentos = Path(destino), Path(documentos)
    destino.mkdir(parents=True, exist_ok=True)
    if documentos.exists() and not documentos.is_dir():
        raise ValueError("La ruta de documentos no es una carpeta.")
    configuracion = conexion()
    nombre = f"respaldo-empaque-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{secrets.token_hex(6)}.enc"
    final = destino / nombre
    temporal = destino / (nombre + ".parcial")
    clave, nonce = secrets.token_bytes(32), secrets.token_bytes(12)
    clave_cifrada = llave_publica.encrypt(clave, padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None))
    cifrador = Cipher(algorithms.AES(clave), modes.GCM(nonce)).encryptor()
    cabecera = MAGIA + struct.pack(">H", len(clave_cifrada)) + clave_cifrada + nonce
    cifrador.authenticate_additional_data(cabecera)
    comando = [ejecutable("pg_dump"), "--format=custom", "--no-owner", "--no-acl", "--host", configuracion["host"], "--port", configuracion["port"], "--username", configuracion["user"], "--dbname", configuracion["dbname"]]
    try:
        with temporal.open("xb") as salida:
            salida.write(cabecera)
            flujo = Cifrador(salida, cifrador)
            with zipfile.ZipFile(flujo, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archivo:
                with tempfile.TemporaryFile() as errores:
                    proceso = subprocess.Popen(comando, stdout=subprocess.PIPE, stderr=errores, env=entorno_pg())
                    try:
                        with archivo.open("base.dump", "w", force_zip64=True) as copia:
                            shutil.copyfileobj(proceso.stdout, copia, length=1024 * 1024)
                    except Exception:
                        proceso.kill()
                        proceso.wait()
                        raise
                    finally:
                        proceso.stdout.close()
                    if proceso.wait():
                        errores.seek(0)
                        raise RuntimeError("Falló pg_dump: " + errores.read().decode("utf-8", errors="replace"))
                if documentos.exists():
                    for ruta in documentos.rglob("*"):
                        if ruta.is_symlink():
                            raise ValueError(f"No se permiten enlaces simbólicos en documentos: {ruta}")
                        if ruta.is_file():
                            archivo.write(ruta, "documentos/" + ruta.relative_to(documentos).as_posix())
            salida.write(cifrador.finalize())
            salida.write(cifrador.tag)
            salida.flush()
            os.fsync(salida.fileno())
        os.replace(temporal, final)
    except Exception:
        temporal.unlink(missing_ok=True)
        raise
    limite = datetime.now(timezone.utc) - timedelta(days=30)
    for anterior in destino.iterdir():
        coincidencia = PATRON.fullmatch(anterior.name)
        if coincidencia and anterior != final and anterior.is_file() and not anterior.is_symlink():
            fecha = datetime.strptime(coincidencia.group(1), "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)
            if fecha < limite:
                anterior.unlink()
    return final


def descifrar(respaldo, privada, clave, salida):
    llave_privada = serialization.load_pem_private_key(Path(privada).read_bytes(), password=clave)
    with Path(respaldo).open("rb") as origen:
        magia = origen.read(len(MAGIA))
        longitud = origen.read(2)
        if magia != MAGIA or len(longitud) != 2:
            raise ValueError("El archivo no es un respaldo de ProducApp.")
        largo = struct.unpack(">H", longitud)[0]
        if largo < 384 or largo > 1024:
            raise ValueError("Cabecera de respaldo no válida.")
        clave_cifrada, nonce = origen.read(largo), origen.read(12)
        if len(clave_cifrada) != largo or len(nonce) != 12:
            raise ValueError("Respaldo incompleto.")
        cabecera = magia + longitud + clave_cifrada + nonce
        clave_aes = llave_privada.decrypt(clave_cifrada, padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None))
        inicio = origen.tell()
        origen.seek(0, os.SEEK_END)
        restante = origen.tell() - inicio - 16
        if restante < 0:
            raise ValueError("Respaldo incompleto.")
        origen.seek(-16, os.SEEK_END)
        etiqueta = origen.read(16)
        origen.seek(inicio)
        descifrador = Cipher(algorithms.AES(clave_aes), modes.GCM(nonce, etiqueta)).decryptor()
        descifrador.authenticate_additional_data(cabecera)
        while restante:
            bloque = origen.read(min(restante, 1024 * 1024))
            if not bloque:
                raise ValueError("Respaldo incompleto.")
            restante -= len(bloque)
            salida.write(descifrador.update(bloque))
        try:
            salida.write(descifrador.finalize())
        except InvalidTag as error:
            raise ValueError("El respaldo fue alterado o no pudo autenticarse.") from error
        salida.seek(0)


def restaurar(respaldo, privada, clave, destino):
    destino = Path(destino)
    if destino.exists():
        raise ValueError("La carpeta de restauración ya existe; indique una ruta nueva.")
    config = conexion()
    with psycopg.connect(**config, password=os.environ.get("BD_CLAVE")) as cn:
        with cn.cursor() as cursor:
            cursor.execute("""
                SELECT EXISTS (
                    SELECT 1 FROM pg_namespace n
                    WHERE n.nspname NOT IN ('pg_catalog', 'information_schema', 'public')
                      AND n.nspname NOT LIKE 'pg\\_%' ESCAPE '\\'
                    UNION ALL
                    SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                    WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','S','f')
                    UNION ALL
                    SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
                    WHERE n.nspname='public'
                    UNION ALL
                    SELECT 1 FROM pg_type t JOIN pg_namespace n ON n.oid=t.typnamespace
                    WHERE n.nspname='public' AND t.typtype IN ('d','e','c','r','m')
                )
            """)
            if cursor.fetchone()[0]:
                raise ValueError("La base de destino no está vacía; la restauración no sobrescribe datos.")
    with tempfile.TemporaryFile() as descifrado:
        descifrar(respaldo, privada, clave, descifrado)
        with zipfile.ZipFile(descifrado) as archivo:
            nombres = archivo.namelist()
            if len(nombres) != len(set(nombres)) or nombres.count("base.dump") != 1:
                raise ValueError("El contenido del respaldo no es válido.")
            for item in archivo.infolist():
                ruta = PurePosixPath(item.filename)
                if item.filename != "base.dump" and (ruta.is_absolute() or ".." in ruta.parts or "\\" in item.filename or ":" in item.filename or not item.filename.startswith("documentos/") or item.is_dir()):
                    raise ValueError("Ruta no permitida dentro del respaldo.")
            if archivo.testzip():
                raise ValueError("El contenido del respaldo está dañado.")
            destino.mkdir(parents=True)
            for item in archivo.infolist():
                if item.filename.startswith("documentos/"):
                    ruta = destino.joinpath(*PurePosixPath(item.filename).parts[1:])
                    ruta.parent.mkdir(parents=True, exist_ok=True)
                    with archivo.open(item) as origen, ruta.open("xb") as salida:
                        shutil.copyfileobj(origen, salida)
            with archivo.open("base.dump") as dump, tempfile.TemporaryFile() as copia:
                shutil.copyfileobj(dump, copia)
                copia.seek(0)
                comando = [ejecutable("pg_restore"), "--exit-on-error", "--single-transaction", "--no-owner", "--no-acl", "--host", config["host"], "--port", config["port"], "--username", config["user"], "--dbname", config["dbname"]]
                resultado = subprocess.run(comando, stdin=copia, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=entorno_pg())
                if resultado.returncode:
                    raise RuntimeError("Falló la restauración de PostgreSQL; revise la carpeta nueva antes de reintentar: " + resultado.stderr.decode("utf-8", errors="replace"))


def main():
    parser = argparse.ArgumentParser(description="Respaldos cifrados de ProducApp")
    sub = parser.add_subparsers(dest="accion", required=True)
    claves = sub.add_parser("generar-claves")
    claves.add_argument("--publica", required=True)
    claves.add_argument("--privada", required=True)
    copia = sub.add_parser("crear")
    copia.add_argument("--publica", required=True)
    copia.add_argument("--destino", default=str(CARPETA))
    restaura = sub.add_parser("restaurar")
    restaura.add_argument("--archivo", required=True)
    restaura.add_argument("--privada", required=True)
    restaura.add_argument("--documentos", required=True)
    args = parser.parse_args()
    if args.accion == "generar-claves":
        clave = getpass.getpass("Contraseña para proteger la clave privada: ")
        if clave != getpass.getpass("Confirme la contraseña: "):
            raise ValueError("Las contraseñas no coinciden.")
        generar_claves(args.publica, args.privada, clave.encode())
        print("Claves creadas. Guarde la privada fuera del equipo y del repositorio.")
    elif args.accion == "crear":
        print(f"Respaldo creado: {crear_respaldo(args.publica, args.destino)}")
    else:
        clave = getpass.getpass("Contraseña de la clave privada: ").encode()
        restaurar(args.archivo, args.privada, clave, args.documentos)
        print("Restauración completada en la base y carpeta indicadas.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError, psycopg.Error, zipfile.BadZipFile) as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)
