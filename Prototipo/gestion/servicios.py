import hashlib
import io
from decimal import Decimal

from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from .auditoria import registrar
from .models import Mapa, VersionMapa


def huella(archivo):
    resumen = hashlib.sha256()
    for bloque in archivo.chunks():
        resumen.update(bloque)
    archivo.seek(0)
    return resumen.hexdigest()


def borrar_archivos_version(version):
    for campo, prefijo in (("archivo_pdf", "mapas/"), ("imagen_mapa", "cartas/imagenes/")):
        archivo = getattr(version, campo)
        if archivo and archivo.name.startswith(prefijo):
            archivo.storage.delete(archivo.name)


def guardar_borrador_version(request, mapa, formulario, tapa, base):
    version = formulario.save(commit=False)
    version.mapa, version.usuario = mapa, request.user
    version.hash_sha256 = huella(formulario.cleaned_data["archivo_pdf"])
    try:
        with transaction.atomic():
            Mapa.objects.select_for_update().get(pk=mapa.pk)
            version.numero = (mapa.versiones.aggregate(n=Max("numero"))["n"] or 0) + 1
            version.save()
            valores = {}
            for bloque, formulario_medida in (("TAPA", tapa), ("BASE", base)):
                medida = formulario_medida.save(commit=False)
                medida.version, medida.bloque = version, bloque
                medida.save()
                valores[bloque] = {k: str(v) for k, v in formulario_medida.cleaned_data.items()}
            registrar(request, "CREAR_VERSION", "version", version.pk,
                      nuevo={"mapa": mapa.codigo, "numero": version.numero, "motivo": version.motivo_cambio,
                             "sha256": version.hash_sha256, "pestana_mm": str(version.pestana_mm),
                             "logo": version.logo, "numerador_sugerido": version.numerador_sugerido,
                             "numero_cajas": version.numero_cajas, "observaciones": version.observaciones,
                             "imagen_mapa": version.imagen_mapa.name if version.imagen_mapa else None, "medidas": valores})
    except Exception:
        borrar_archivos_version(version)
        raise
    return version


@transaction.atomic
def publicar_version(request, version_id):
    version = VersionMapa.objects.select_related("mapa").get(pk=version_id)
    Mapa.objects.select_for_update().get(pk=version.mapa_id)
    version = VersionMapa.objects.select_for_update().get(pk=version_id)
    if version.estado != VersionMapa.BORRADOR:
        raise ValueError("Solo se pueden publicar versiones en borrador.")
    if version.pestana_mm is None:
        raise ValueError("La versión debe tener la pestaña del mapa.")
    if set(version.medidas.values_list("bloque", flat=True)) != {"TAPA", "BASE"}:
        raise ValueError("La versión debe tener medidas de tapa y base.")
    anterior = version.mapa.versiones.filter(estado=VersionMapa.VIGENTE).first()
    if anterior:
        anterior.estado = VersionMapa.OBSOLETA
        anterior.save(update_fields=["estado"])
    version.estado = VersionMapa.VIGENTE
    version.fecha_publicacion = timezone.now()
    version.save(update_fields=["estado", "fecha_publicacion"])
    registrar(request, "PUBLICAR_VERSION", "version", version.pk,
              anterior={"version_vigente": anterior.numero if anterior else None},
              nuevo={"version_vigente": version.numero})


def formulas_html(medidas):
    largo = Decimal(str(medidas["tapa_largo"]))
    ancho = Decimal(str(medidas["tapa_ancho"]))
    pestana = Decimal(str(medidas["pestana"]))
    tapa = [largo + 20, ancho + 25, pestana + 3]
    base = [largo + 5, ancho + 10, tapa[2]]
    return {
        "tapa_caja": [str(v) for v in tapa],
        "tapa_lamina": [str(tapa[0] + 2 * tapa[2]), str(tapa[1] + 2 * tapa[2])],
        "base_caja": [str(v) for v in base],
        "base_lamina": [str(base[0] + 2 * base[2]), str(base[1] + 2 * base[2])],
    }


def pdf_carta(carta):
    salida = io.BytesIO()
    pdf = canvas.Canvas(salida, pagesize=letter)
    pdf.setTitle(f"Carta de producción {carta.numerador}")
    escala = min((letter[0] - 32) / 945, (letter[1] - 32) / 1140)
    pdf.translate((letter[0] - 945 * escala) / 2, (letter[1] - 1140 * escala) / 2)
    pdf.scale(escala, escala)
    medidas = carta.medidas_carta
    formula = medidas["formulas"]
    detalle = carta.pedido.lineas.get(mapa_id=carta.version.mapa_id)
    fecha = carta.pedido.fecha_entrega
    dias = ("LUNES", "MARTES", "MIERCOLES", "JUEVES", "VIERNES", "SABADO", "DOMINGO")
    fecha_texto = fecha.strftime("%d/%m/%Y")
    dia = dias[fecha.weekday()]

    def caja(x, y, w, h, texto="", fondo=None, borde=True, tamano=9, alinear="centro"):
        pdf.saveState()
        if fondo:
            pdf.setFillColor(colors.HexColor(fondo))
            pdf.rect(x, 1140-y-h, w, h, fill=1, stroke=0)
        if borde:
            pdf.setStrokeColor(colors.black)
            pdf.setLineWidth(1)
            pdf.rect(x, 1140-y-h, w, h, fill=0, stroke=1)
        pdf.setFillColor(colors.black)
        pdf.setFont("Helvetica-Bold", tamano)
        texto = str(texto)
        pdf.saveState()
        ruta = pdf.beginPath()
        ruta.rect(x, 1140-y-h, w, h)
        pdf.clipPath(ruta, stroke=0)
        if alinear == "izquierda":
            pdf.drawString(x+3, 1140-y-h/2-tamano*.35, texto)
        else:
            pdf.drawCentredString(x+w/2, 1140-y-h/2-tamano*.35, texto)
        pdf.restoreState()
        pdf.restoreState()

    def vertical(x, y, texto, tamano):
        pdf.saveState()
        pdf.translate(x, 1140-y)
        pdf.rotate(-90)
        pdf.setFont("Helvetica-Bold", tamano)
        pdf.drawString(0, 0, texto)
        pdf.restoreState()

    def tabla(x, y, ancho, titulo, filas, etiqueta=0, fondo=None):
        caja(x, y, ancho, 14, titulo)
        for i, (nombre, valor) in enumerate(filas):
            if etiqueta:
                caja(x, y+14+i*14, etiqueta, 14, nombre)
            caja(x+etiqueta, y+14+i*14, ancho-etiqueta, 14, valor, fondo=fondo if etiqueta else None)

    for es_tapa, y in ((True, 47), (False, 612)):
        color = "#adb9ca" if es_tapa else "#a6a6a6"
        cy = y + (237 if es_tapa else 203)
        by = cy + 146
        caja(55, y, 842 if es_tapa else 740, 19, "CARTA DE PRODUCCION LEGO", "#d0cece", False, 11)
        caja(179 if es_tapa else 192, y+27, 112, 14, carta.numerador, borde=False, tamano=10)
        hoy = timezone.localdate().strftime("%d/%m/%Y" if es_tapa else "%d-%m-%y")
        caja(385 if es_tapa else 55, y+27, 110, 14, hoy, borde=False, tamano=8)
        if es_tapa:
            caja(55, y+27, 110, 14, "LOGO: " + carta.logo, borde=False, tamano=10, alinear="izquierda")
        caja(440, y+30, 110, 12, "MAPA DE TROQUELADO", borde=False, tamano=8)
        caja(459, y+45, 131, 54)
        if carta.imagen_mapa:
            with carta.imagen_mapa.open("rb") as imagen:
                pdf.drawImage(ImageReader(imagen), 459, 1140-(y+45)-54, 131, 54, preserveAspectRatio=True, anchor="c", mask="auto")
        caja(693, y+18, 100, 54)
        caja(261 if es_tapa else 190, y+(55 if es_tapa else 46), 100, 13, "OBSERVACIONES", borde=False, tamano=10)
        caja(203 if es_tapa else 137, y+(72 if es_tapa else 66), 242 if es_tapa else 198, 153 if es_tapa else 94)
        cuadro_x, cuadro_y, cuadro_w = (203, y+72, 242) if es_tapa else (137, y+66, 198)
        for i, linea in enumerate(carta.observaciones.splitlines()[:8 if es_tapa else 5]):
            caja(cuadro_x+2, cuadro_y+3+i*12, cuadro_w-4, 12, linea, borde=False, tamano=10, alinear="izquierda")
        caja(727 if es_tapa else 718, y+(105 if es_tapa else 95), 50, 10, "TURNO", borde=False, tamano=8)
        caja(712 if es_tapa else 703, y+(135 if es_tapa else 108), 80, 22, carta.turno, borde=False, tamano=20)
        caja(478 if es_tapa else 475, y+(162 if es_tapa else 145), 70, 10, "FECHA", borde=False, tamano=8)
        caja(466 if es_tapa else 463, y+(182 if es_tapa else 161), 80, 13, dia, borde=False, tamano=11)
        caja(466 if es_tapa else 463, y+(199 if es_tapa else 178), 80, 13, fecha_texto, borde=False, tamano=11)
        lx, ly, lh = (538, y+173, 42) if es_tapa else (536, y+134, 54)
        caja(lx, ly, 257, lh)
        caja(lx, ly, 98, lh, "MEDIDA DE LAMINA", tamano=8)
        vertical(812, y+(165 if es_tapa else 152), f"{dia} {fecha_texto}", 13)
        vertical(850, y+(58 if es_tapa else 73), f"{'TAPA' if es_tapa else 'BASE'}    {carta.lote.codigo}", 46)
        caja(55, cy, 555, 18, fondo=color, borde=False)
        caja(60, cy, 160, 18, carta.version.mapa.codigo, borde=False, tamano=10, alinear="izquierda")
        caja(230, cy, 380, 18, carta.version.mapa.referencia_producto, borde=False, tamano=11)
        if es_tapa:
            caja(60, cy+22, 380, 12, carta.pedido.cliente, borde=False, tamano=10, alinear="izquierda")
        else:
            caja(55, cy+36, 90, 20, "BASE", borde=False, tamano=16, alinear="izquierda")
        caja(445, cy+22, 68, 10, "CANTIDAD", borde=False, tamano=8)
        caja(445, cy+36, 68, 15, detalle.cantidad, fondo=color, borde=False)
        if not es_tapa:
            caja(540, cy+22, 95, 10, "LOTE", borde=False, tamano=8)
        caja(538, cy+36, 97, 15, carta.lote.codigo, fondo=None if es_tapa else color, borde=es_tapa, tamano=8)
        if not es_tapa:
            caja(695, cy+22, 98, 10, "# CAJA", borde=False, tamano=8)
        caja(695, cy+36, 98, 15, carta.numero_cajas or "", fondo=color, borde=False)
        filas = [("LARGO", medidas["tapa_largo"]), ("ANCHO", medidas["tapa_ancho"]), ("PESTAÑA", medidas["pestana"])]
        tabla(330, cy+60, 183, "MEDIDAS DE MAPA" if es_tapa else "MEDIDAS MAPA", filas, 110, color)
        clave = "tapa" if es_tapa else "base"
        tabla(538, cy+60, 147, "LAMINA" if es_tapa else "MEDIDA LAMINA", [("", v) for v in formula[clave+"_lamina"]])
        tabla(695, cy+60, 98, "MEDIDA CAJA", [("", v) for v in formula[clave+"_caja"]])
        caja(55, cy+115, 300, 12, "OK PRODUCIR: ____________________________", borde=False, alinear="izquierda")
        caja(55, cy+124, 385, 17, "VERIFICACION DE MEDIDAS", "#d9d9d9", False)
        caja(447, cy+124, 348, 17, "VERIFICACION DE ELEMENTOS ADICIONALES", "#d9d9d9", False)
        caja(55, by, 385, 160)
        caja(447, by, 348, 160)
        for texto, x, ancho in (("NOMBRE DEL RESPONSABLE",63,142),("LARGO",233,37),("ANCHO",283,37),("PESTAÑA",333,37),("CANTIDAD",378,55)):
            caja(x, by+6, ancho, 12, texto, borde=False, tamano=8)
        for i, nombre in enumerate(("TROQUELADO", "RANURADO", "NIVELADO", "GRAPADO")):
            rr = by+26+i*33
            caja(63, rr+8, 165, 12, nombre+" _______________", borde=False, tamano=8, alinear="izquierda")
            for x, ancho in ((233,37),(283,37),(333,37),(378,55)):
                caja(x, rr, ancho, 26)
        caja(450, by+3, 342, 10, "MARCAR CON (SI) O (NO) SEGÚN SEA LA NECESIDAD DEL LOTE", borde=False, tamano=7)
        if es_tapa:
            for i, (izq, der) in enumerate(zip(("IMAGEN", "ISO-C.BARRA-REF", "NUMERADOR", "NUMERADOR DE CAJA"), ("DELICADO / FRAGIL", "ISO/EXPORTA", "CAJA DE RELLENO", "LAMINA DE RELLENO"))):
                caja(455, by+26+i*33, 105, 30, izq, borde=False, tamano=8, alinear="izquierda")
                caja(563, by+22+i*33, 36, 30)
                caja(608, by+26+i*33, 110, 30, der, borde=False, tamano=8)
                caja(722, by+22+i*33, 36, 30)
        else:
            caja(535, by+40, 110, 26, "ETIQUETA LOTE", borde=False, tamano=8)
            caja(650, by+36, 35, 26)
    pdf.setDash(4, 4)
    pdf.setLineWidth(3)
    pdf.line(55, 1140-604, 790, 1140-604)
    pdf.showPage()
    pdf.save()
    salida.seek(0)
    return salida
