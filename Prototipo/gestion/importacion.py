import csv
import io
import re
import unicodedata
import zipfile
from datetime import date, datetime
from pathlib import Path
from xml.etree.ElementTree import ParseError

import openpyxl
import xlrd
from defusedxml.common import DefusedXmlException
from django.core.exceptions import ValidationError
from django.utils import timezone
from openpyxl.utils.exceptions import InvalidFileException
from pypdf import PdfReader
from pypdf.errors import PdfReadError


ALIAS = {
    "lote": ("lote",), "ref": ("ref", "referencia"),
    "nombre": ("nombre del mueble", "nombre", "mueble", "producto"),
    "cantidad": ("cant", "cant.", "cantidad"), "cliente": ("cliente",),
    "turno": ("turno",), "fecha": ("fecha de entrega", "fecha"),
}
MAX_FILAS = 10000
MAX_COLUMNAS = 100


def normalizar(valor):
    texto = unicodedata.normalize("NFKD", str(valor or ""))
    return " ".join("".join(c for c in texto if not unicodedata.combining(c)).casefold().split())


def cabeceras(fila):
    columnas = [normalizar(v) for v in fila]
    indices = {}
    for campo, alternativas in ALIAS.items():
        encontrados = [i for i, nombre in enumerate(columnas) if nombre in alternativas]
        if len(encontrados) != 1:
            return None
        indices[campo] = encontrados[0]
    return indices


def filas_csv(archivo):
    try:
        texto = archivo.read().decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ValidationError("El CSV debe estar guardado en UTF-8.") from error
    try:
        dialecto = csv.Sniffer().sniff(texto[:8192], delimiters=",;\t")
        return list(csv.reader(io.StringIO(texto, newline=""), dialecto, strict=True))
    except csv.Error as error:
        raise ValidationError("No se pudo leer el CSV; revise sus separadores y comillas.") from error


def filas_xlsx(archivo):
    try:
        with zipfile.ZipFile(archivo) as comprimido:
            if sum(i.file_size for i in comprimido.infolist()) > 50 * 1024 * 1024:
                raise ValidationError("El contenido descomprimido del Excel supera 50 MB.")
        archivo.seek(0)
        libro = openpyxl.load_workbook(archivo, read_only=True, data_only=False)
        try:
            nombre = next((n for n in libro.sheetnames if normalizar(n) == "datos"), libro.sheetnames[0])
            if libro[nombre].max_column and libro[nombre].max_column > MAX_COLUMNAS:
                raise ValidationError("El Excel supera 100 columnas.")
            filas = []
            for fila in libro[nombre].iter_rows():
                if len(filas) > MAX_FILAS:
                    raise ValidationError("El archivo supera 10.000 filas.")
                valores = []
                for celda in fila:
                    if celda.data_type == "f":
                        raise ValidationError("El Excel contiene fórmulas. Guarde sus valores antes de importar.")
                    valor = celda.value
                    if isinstance(valor, (int, float)) and not isinstance(valor, bool) and re.fullmatch(r"0+", celda.number_format or ""):
                        if float(valor).is_integer():
                            valor = str(int(valor)).zfill(len(celda.number_format))
                    valores.append(valor)
                filas.append(valores)
            return filas
        finally:
            libro.close()
    except (zipfile.BadZipFile, InvalidFileException, KeyError, ValueError, IndexError, EOFError, ParseError, DefusedXmlException) as error:
        raise ValidationError("El archivo XLSX no es válido.") from error


def filas_xls(archivo):
    try:
        libro = xlrd.open_workbook(file_contents=archivo.read())
        hoja = next((libro.sheet_by_name(n) for n in libro.sheet_names() if normalizar(n) == "datos"), libro.sheet_by_index(0))
        if hoja.nrows > MAX_FILAS + 1:
            raise ValidationError("El archivo supera 10.000 filas.")
        if hoja.ncols > MAX_COLUMNAS:
            raise ValidationError("El Excel supera 100 columnas.")
        return [[xlrd.xldate.xldate_as_datetime(c.value, libro.datemode) if c.ctype == xlrd.XL_CELL_DATE else c.value for c in hoja.row(i)] for i in range(hoja.nrows)]
    except (xlrd.XLRDError, IndexError, ValueError) as error:
        raise ValidationError("El archivo XLS no es válido.") from error


def filas_pdf(archivo):
    try:
        if archivo.read(5) != b"%PDF-":
            raise ValidationError("El archivo no es un PDF válido.")
        archivo.seek(0)
        documento = PdfReader(archivo)
        if documento.is_encrypted or len(documento.pages) > 100:
            raise ValidationError("El PDF no debe estar cifrado ni superar 100 páginas.")
        filas = []
        for pagina in documento.pages:
            texto = pagina.extract_text(extraction_mode="layout") or ""
            if len(texto) > 2 * 1024 * 1024:
                raise ValidationError("Una página del PDF contiene demasiado texto.")
            for linea in texto.splitlines():
                if linea.strip():
                    filas.append(re.split(r"\s*\|\s*|\t+|\s{2,}", linea.strip()))
                    if len(filas) > MAX_FILAS + 100:
                        raise ValidationError("El PDF contiene demasiadas filas.")
        return filas
    except (PdfReadError, EOFError) as error:
        raise ValidationError("El PDF está dañado o no se puede leer.") from error


def texto(valor):
    if valor is None:
        return ""
    if isinstance(valor, float) and valor.is_integer():
        return str(int(valor))
    return str(valor).strip()


def fecha_valida(valor):
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    for formato in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(texto(valor), formato).date()
        except ValueError:
            continue
    raise ValueError("fecha no válida")


def leer_archivo(archivo):
    extension = Path(archivo.name).suffix.lower()
    lectores = {".csv": filas_csv, ".xlsx": filas_xlsx, ".xls": filas_xls, ".pdf": filas_pdf}
    if extension not in lectores:
        raise ValidationError("Formato de archivo no admitido.")
    filas = lectores[extension](archivo)
    indice_cabecera = next((i for i, fila in enumerate(filas[:20]) if cabeceras(fila)), None)
    if indice_cabecera is None:
        raise ValidationError("No se encontró una tabla legible con las columnas LOTE, REF, NOMBRE DEL MUEBLE, CANT., CLIENTE, TURNO y FECHA DE ENTREGA. En PDF debe contener texto tabular reconocible; no se admiten imágenes escaneadas.")
    indices = cabeceras(filas[indice_cabecera])
    registros = []
    for numero, fila in enumerate(filas[indice_cabecera + 1:], start=indice_cabecera + 2):
        if not any(texto(v) for v in fila):
            continue
        if cabeceras(fila):
            continue
        if len(fila) <= max(indices.values()):
            raise ValidationError(f"Fila {numero}: faltan columnas. No se importó ningún registro.")
        valores = {campo: fila[i] for campo, i in indices.items()}
        datos = {campo: texto(valor) for campo, valor in valores.items()}
        if not all(datos.values()):
            raise ValidationError(f"Fila {numero}: todos los campos son obligatorios.")
        try:
            datos["fecha"] = fecha_valida(valores["fecha"])
            if not re.fullmatch(r"\d+", datos["cantidad"]) or int(datos["cantidad"]) < 1:
                raise ValueError("cantidad")
            datos["cantidad"] = int(datos["cantidad"])
        except ValueError as error:
            raise ValidationError(f"Fila {numero}: cantidad o fecha no válida.") from error
        if datos["fecha"] < timezone.localdate():
            raise ValidationError(f"Fila {numero}: la fecha de entrega no puede ser anterior a hoy.")
        if len(datos["lote"]) > 30 or len(datos["ref"]) > 30 or len(datos["cliente"]) > 120 or len(datos["turno"]) > 20 or datos["cantidad"] > 2147483647:
            raise ValidationError(f"Fila {numero}: uno de los valores supera el tamaño permitido.")
        registros.append(datos)
        if len(registros) > MAX_FILAS:
            raise ValidationError("El archivo supera 10.000 registros.")
    if not registros:
        raise ValidationError("El archivo no contiene registros.")
    primero = registros[0]
    if any(normalizar(r["cliente"]) != normalizar(primero["cliente"]) or r["fecha"] != primero["fecha"] for r in registros):
        raise ValidationError("Un archivo corresponde a un solo pedido: todas las filas deben tener el mismo cliente y fecha de entrega.")
    return registros
