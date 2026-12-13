from datetime import timedelta
from decimal import Decimal
import io
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.test import TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from openpyxl import Workbook
from reportlab.pdfgen import canvas
from pypdf import PdfReader
from PIL import Image

from .forms import MedidaForm, VersionForm
from .models import Auditoria, Carta, DetallePedido, Lote, Mapa, MedidaMapa, Pedido, Usuario, VersionMapa
from .servicios import formulas_html


class PruebasPrototipo(TransactionTestCase):
    def setUp(self):
        temporal = TemporaryDirectory()
        self.addCleanup(temporal.cleanup)
        configuracion = override_settings(MEDIA_ROOT=temporal.name)
        configuracion.enable()
        self.addCleanup(configuracion.disable)
        self.empaque = Usuario.objects.create_user(username="empaque", password="Seguridad123", nombre_completo="Empaque", rol=Usuario.EMPAQUE)
        self.calidad = Usuario.objects.create_user(username="calidad", password="Seguridad123", nombre_completo="Calidad", rol=Usuario.CALIDAD)
        self.mapa = Mapa.objects.create(codigo="M1", referencia_producto="Referencia")

    def version(self, numero, estado="BORRADOR"):
        version = VersionMapa.objects.create(mapa=self.mapa, numero=numero, estado=estado, archivo_pdf="mapas/prueba.pdf", hash_sha256="a" * 64, motivo_cambio="Motivo de prueba", pestana_mm=10, usuario=self.calidad)
        for bloque in ("TAPA", "BASE"):
            MedidaMapa.objects.create(version=version, bloque=bloque, largo_mm=100, ancho_mm=80, alto_mm=10, cantidad=1)
        return version

    def test_bloqueo_y_hash(self):
        self.assertTrue(self.empaque.password.startswith("pbkdf2_sha256$"))
        for _ in range(5):
            self.client.post(reverse("ingresar"), {"usuario": "empaque", "contrasena": "incorrecta"})
        self.empaque.refresh_from_db()
        self.assertEqual(self.empaque.intentos_fallidos, 5)
        self.assertGreater(self.empaque.bloqueado_hasta, timezone.now())
        self.client.post(reverse("ingresar"), {"usuario": "empaque", "contrasena": "Seguridad123"})
        self.assertNotIn("_auth_user_id", self.client.session)
        self.empaque.bloqueado_hasta = timezone.now() - timedelta(seconds=1)
        self.empaque.save()
        self.client.post(reverse("ingresar"), {"usuario": "empaque", "contrasena": "Seguridad123"})
        self.assertIn("_auth_user_id", self.client.session)

    def test_permisos_en_servidor_y_auditoria(self):
        self.client.force_login(self.empaque)
        respuesta = self.client.get(reverse("usuarios"))
        self.assertEqual(respuesta.status_code, 403)
        self.assertTrue(Auditoria.objects.filter(accion="ACCESO_DENEGADO").exists())

    def test_pantallas_por_rol(self):
        administrador = Usuario.objects.create_user(username="admin", password="Seguridad123", nombre_completo="Administrador", rol=Usuario.ADMINISTRADOR)
        produccion = Usuario.objects.create_user(username="produccion", password="Seguridad123", nombre_completo="Producción", rol=Usuario.PRODUCCION)
        for usuario, rutas in [
            (self.empaque, ["inicio", "pedidos", "pedido_nuevo", "mapas", "mapa_nuevo", "cartas", "lote_nuevo"]),
            (self.calidad, ["inicio", "pedidos", "mapas", "mapa_nuevo", "auditoria"]),
            (produccion, ["inicio", "pedidos", "pedido_nuevo", "mapas", "auditoria"]),
            (administrador, ["inicio", "mapas", "usuarios", "usuario_nuevo", "auditoria"]),
        ]:
            self.client.force_login(usuario)
            for ruta in rutas:
                with self.subTest(rol=usuario.rol, ruta=ruta):
                    self.assertEqual(self.client.get(reverse(ruta)).status_code, 200)

    def test_inactividad(self):
        self.client.force_login(self.empaque)
        sesion = self.client.session
        sesion["ultima_actividad"] = 1
        sesion.save()
        self.assertRedirects(self.client.get(reverse("inicio")), reverse("ingresar"))
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_validacion_medidas_y_pdf(self):
        for valor in ("0", "5000.01"):
            form = MedidaForm({"largo_mm": valor, "ancho_mm": "1", "alto_mm": "1", "cantidad": "1"})
            self.assertFalse(form.is_valid())
        form = VersionForm({"motivo_cambio": "Cambio válido", "pestana_mm": "10"}, {"archivo_pdf": SimpleUploadedFile("falso.pdf", b"no es pdf")})
        self.assertFalse(form.is_valid())

    def test_publicacion_y_unicidad(self):
        antigua = self.version(1, "VIGENTE")
        nueva = self.version(2)
        self.client.force_login(self.calidad)
        self.client.post(reverse("version_publicar", args=[nueva.pk]))
        antigua.refresh_from_db()
        nueva.refresh_from_db()
        self.assertEqual((antigua.estado, nueva.estado), ("OBSOLETA", "VIGENTE"))
        self.assertTrue(Auditoria.objects.filter(accion="PUBLICAR_VERSION").exists())
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.version(3, "VIGENTE")

    def test_carta_conserva_version_y_se_bloquea_edicion(self):
        version = self.version(1, "VIGENTE")
        pedido = Pedido.objects.create(numero="P1", cliente="Cliente", fecha_entrega=timezone.localdate(), usuario=self.empaque)
        linea = DetallePedido.objects.create(pedido=pedido, mapa=self.mapa, cantidad=1)
        lote = Lote.objects.create(codigo="L1", fecha=timezone.localdate())
        self.client.force_login(self.empaque)
        self.client.post(reverse("carta_nueva", args=[linea.pk]), {"lote": lote.pk})
        carta = Carta.objects.get()
        imagen = io.BytesIO()
        Image.new("RGB", (8, 8), "blue").save(imagen, format="PNG")
        respuesta = self.client.post(reverse("carta_editar", args=[carta.pk]), {
            "numerador": 1, "lote": lote.pk, "logo": "LOGO", "turno": "2",
            "numero_cajas": 3, "observaciones": "Revisar medidas",
            "imagen_mapa": SimpleUploadedFile("mapa.png", imagen.getvalue(), content_type="image/png"),
            "tapa_largo": "100", "tapa_ancho": "80", "tapa_alto": "10",
            "base_largo": "100", "base_ancho": "80", "base_alto": "10", "pestana": "10",
        })
        self.assertEqual(respuesta.status_code, 302)
        self.client.post(reverse("carta_emitir", args=[carta.pk]))
        carta.refresh_from_db()
        self.assertEqual(carta.estado, "EMITIDA")
        self.assertEqual(carta.version, version)
        respuesta = self.client.get(reverse("carta_pdf", args=[carta.pk]))
        self.assertEqual(respuesta.status_code, 200)
        contenido = b"".join(respuesta.streaming_content)
        respuesta.close()
        pdf = PdfReader(io.BytesIO(contenido))
        self.assertEqual(len(pdf.pages), 1)
        texto = pdf.pages[0].extract_text()
        for campo in ("CARTA DE PRODUCCION LEGO", "VERIFICACION DE MEDIDAS", "TROQUELADO", "ETIQUETA LOTE", "Cliente", "Revisar medidas"):
            self.assertIn(campo, texto)
        self.assertTrue(pdf.pages[0].images)
        pedido.cliente = "Nombre modificado"
        pedido.save()
        respuesta = self.client.get(reverse("carta_pdf", args=[carta.pk]))
        self.assertEqual(contenido, b"".join(respuesta.streaming_content))
        respuesta.close()
        self.client.post(reverse("carta_editar", args=[carta.pk]), {"numerador": 99})
        carta.refresh_from_db()
        self.assertEqual(carta.numerador, 1)

    def test_fallo_pdf_no_emite(self):
        version = self.version(1, "VIGENTE")
        pedido = Pedido.objects.create(numero="P1", cliente="Cliente", fecha_entrega=timezone.localdate(), usuario=self.empaque)
        lote = Lote.objects.create(codigo="L1", fecha=timezone.localdate())
        carta = Carta.objects.create(numerador=1, pedido=pedido, version=version, lote=lote, usuario=self.empaque, medidas_carta={})
        self.client.force_login(self.empaque)
        with patch("gestion.views.pdf_carta", side_effect=ValueError("error PDF")):
            with self.assertRaises(ValueError):
                self.client.post(reverse("carta_emitir", args=[carta.pk]))
        carta.refresh_from_db()
        self.assertEqual(carta.estado, "BORRADOR")

    def test_formulas_del_html(self):
        resultado = formulas_html({"tapa_largo": Decimal("100"), "tapa_ancho": Decimal("80"), "pestana": Decimal("10")})
        self.assertEqual(resultado["tapa_caja"], ["120", "105", "13"])
        self.assertEqual(resultado["base_lamina"], ["131", "116"])

    def test_crear_y_editar_borrador(self):
        self.client.force_login(self.empaque)
        medidas = {
            "tapa-largo_mm": "100", "tapa-ancho_mm": "80", "tapa-alto_mm": "10", "tapa-cantidad": "1",
            "base-largo_mm": "90", "base-ancho_mm": "70", "base-alto_mm": "10", "base-cantidad": "1",
        }
        with TemporaryDirectory() as carpeta, override_settings(MEDIA_ROOT=carpeta):
            archivo = io.BytesIO()
            documento = canvas.Canvas(archivo)
            documento.drawString(40, 800, "Mapa")
            documento.save()
            datos = {**medidas, "motivo_cambio": "Registro inicial", "pestana_mm": "10", "archivo_pdf": SimpleUploadedFile("mapa.pdf", archivo.getvalue())}
            respuesta = self.client.post(reverse("version_nueva", args=[self.mapa.pk]), datos)
            self.assertEqual(respuesta.status_code, 302)
            version = VersionMapa.objects.get()
            self.assertEqual(self.client.get(reverse("mapa_detalle", args=[self.mapa.pk])).status_code, 200)
            respuesta_pdf = self.client.get(reverse("version_pdf", args=[version.pk]))
            self.assertEqual(respuesta_pdf.status_code, 200)
            respuesta_pdf.close()
            datos = {**medidas, "motivo_cambio": "Motivo actualizado", "pestana_mm": "10", "tapa-largo_mm": "150"}
            respuesta = self.client.post(reverse("version_editar", args=[version.pk]), datos)
            self.assertEqual(respuesta.status_code, 302)
            version.refresh_from_db()
            self.assertEqual(version.motivo_cambio, "Motivo actualizado")
            self.assertEqual(version.medidas.get(bloque="TAPA").largo_mm, Decimal("150"))
            self.assertTrue(Auditoria.objects.filter(accion="EDITAR_VERSION").exists())

    def test_importacion_csv_atomica_y_busqueda(self):
        self.client.force_login(self.empaque)
        fecha = timezone.localdate().isoformat()
        cabecera = "LOTE;REF;NOMBRE DEL MUEBLE;CANT.;CLIENTE;TURNO;FECHA DE ENTREGA\n"
        def subir(numero, contenido):
            return self.client.post(reverse("cargar_archivo"), {"numero": numero, "archivo": SimpleUploadedFile("datos.csv", contenido.encode())})
        respuesta = subir("P1", cabecera + f"L1;M1;Referencia;4;Cliente;Noche;{fecha}\n")
        self.assertRedirects(respuesta, reverse("pedidos"))
        linea = DetallePedido.objects.get()
        self.assertEqual((linea.codigo_lote, linea.turno, linea.cantidad), ("L1", "Noche", 4))
        self.assertTrue(Auditoria.objects.filter(accion="IMPORTAR_PEDIDO").exists())
        self.assertContains(self.client.get(reverse("pedidos"), {"q": "L1", "turno": "Noche"}), "Referencia")
        self.assertContains(self.client.get(reverse("mapas"), {"cliente": "Cliente"}), "M1")
        respuesta = subir("P2", cabecera + f"L2;M1;Referencia;4;Cliente;Noche;{fecha}\nL3;NOEXISTE;Otro;2;Cliente;Noche;{fecha}\n")
        self.assertContains(respuesta, "No se importó", status_code=200)
        self.assertFalse(Pedido.objects.filter(numero="P2").exists())

    def test_importacion_excel_y_pdf(self):
        from .importacion import leer_archivo
        cabecera = ["LOTE", "REF", "NOMBRE DEL MUEBLE", "CANT.", "CLIENTE", "TURNO", "FECHA DE ENTREGA"]
        fecha = timezone.localdate().isoformat()
        libro = Workbook()
        hoja = libro.active
        hoja.append(cabecera)
        hoja.append(["L1", "M1", "Referencia", 4, "Cliente", "Noche", fecha])
        datos = io.BytesIO()
        libro.save(datos)
        libro.close()
        registros = leer_archivo(SimpleUploadedFile("datos.xlsx", datos.getvalue()))
        self.assertEqual(registros[0]["cantidad"], 4)
        datos = io.BytesIO()
        pdf = canvas.Canvas(datos)
        pdf.setFont("Courier", 8)
        pdf.drawString(20, 800, " | ".join(cabecera))
        pdf.drawString(20, 780, f"L1 | M1 | Referencia | 4 | Cliente | Noche | {fecha}")
        pdf.save()
        registros = leer_archivo(SimpleUploadedFile("datos.pdf", datos.getvalue()))
        self.assertEqual(registros[0]["ref"], "M1")

    def test_archivos_invalidos_y_roles(self):
        self.client.force_login(self.empaque)
        for nombre, datos in (("sin-tabla.pdf", b"%PDF-1.4\n%%EOF"), ("invalido.xlsx", b"no es excel")):
            respuesta = self.client.post(reverse("cargar_archivo"), {"numero": "P", "archivo": SimpleUploadedFile(nombre, datos)})
            self.assertEqual(respuesta.status_code, 200)
            self.assertTrue(respuesta.context["form"].errors)
        self.assertFalse(Pedido.objects.exists())
        self.client.force_login(self.calidad)
        self.assertEqual(self.client.get(reverse("cargar_archivo")).status_code, 403)
        self.assertEqual(self.client.get(reverse("lotes")).status_code, 403)

    def test_editar_pedido_y_bloqueo_por_carta(self):
        version = self.version(1, "VIGENTE")
        pedido = Pedido.objects.create(numero="P1", cliente="Cliente", fecha_entrega=timezone.localdate(), usuario=self.empaque)
        linea = DetallePedido.objects.create(pedido=pedido, mapa=self.mapa, cantidad=1)
        datos = {"numero": "P1", "cliente": "Nuevo cliente", "fecha_entrega": timezone.localdate().isoformat(),
                 "lineas-TOTAL_FORMS": "1", "lineas-INITIAL_FORMS": "1", "lineas-MIN_NUM_FORMS": "1", "lineas-MAX_NUM_FORMS": "1000",
                 "lineas-0-id": str(linea.pk), "lineas-0-mapa": str(self.mapa.pk), "lineas-0-cantidad": "4", "lineas-0-codigo_lote": "L1", "lineas-0-turno": "Día"}
        self.client.force_login(self.empaque)
        respuesta = self.client.post(reverse("pedido_editar", args=[pedido.pk]), datos)
        self.assertRedirects(respuesta, reverse("pedidos"))
        linea.refresh_from_db()
        self.assertEqual((linea.cantidad, linea.codigo_lote), (4, "L1"))
        self.assertTrue(Auditoria.objects.filter(accion="EDITAR_PEDIDO").exists())
        lote = Lote.objects.create(codigo="Grupo", fecha=timezone.localdate())
        Carta.objects.create(numerador=1, pedido=pedido, version=version, lote=lote, usuario=self.empaque, medidas_carta={})
        datos["cliente"] = "No permitido"
        self.client.post(reverse("pedido_editar", args=[pedido.pk]), datos)
        pedido.refresh_from_db()
        self.assertEqual(pedido.cliente, "Nuevo cliente")

    def test_lotes_y_vista_previa_carta(self):
        self.version(1, "VIGENTE")
        pedido = Pedido.objects.create(numero="P1", cliente="Cliente", fecha_entrega=timezone.localdate(), usuario=self.empaque)
        linea = DetallePedido.objects.create(pedido=pedido, mapa=self.mapa, cantidad=1, codigo_lote="L1")
        self.client.force_login(self.empaque)
        datos = {"codigo": "Grupo", "estado": "Activo", "fecha": timezone.localdate().isoformat(), "registros": [linea.pk], "observaciones": ""}
        self.assertRedirects(self.client.post(reverse("lote_nuevo"), datos), reverse("lotes"))
        lote = Lote.objects.get()
        self.assertContains(self.client.get(reverse("lotes"), {"q": "L1", "estado": "Activo"}), "Grupo")
        self.client.post(reverse("carta_nueva", args=[linea.pk]), {"lote": lote.pk})
        carta = Carta.objects.get()
        respuesta = self.client.get(reverse("carta_previa", args=[carta.pk]))
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta["X-Frame-Options"], "SAMEORIGIN")
        self.assertEqual(len(PdfReader(io.BytesIO(b"".join(respuesta.streaming_content))).pages), 1)
        respuesta.close()
        self.assertContains(self.client.get(reverse("cartas"), {"q": "L1"}), "Grupo")
        datos["registros"] = []
        respuesta = self.client.post(reverse("lote_editar", args=[lote.pk]), datos)
        self.assertContains(respuesta, "No se puede retirar")
        self.assertTrue(lote.registros.filter(pk=linea.pk).exists())

    def test_troquelado_crea_version_y_calidad_publica(self):
        archivo = io.BytesIO()
        documento = canvas.Canvas(archivo)
        documento.drawString(40, 800, "Mapa")
        documento.save()
        datos = {"mapa-codigo": "M2", "mapa-referencia_producto": "Mueble",
                 "motivo_cambio": "Registro inicial", "pestana_mm": "10",
                 "archivo_pdf": SimpleUploadedFile("mapa.pdf", archivo.getvalue()),
                 "tapa-largo_mm": "100", "tapa-ancho_mm": "80", "tapa-alto_mm": "10", "tapa-cantidad": "1",
                 "base-largo_mm": "90", "base-ancho_mm": "70", "base-alto_mm": "10", "base-cantidad": "1"}
        self.client.force_login(self.empaque)
        self.assertContains(self.client.get(reverse("troquelado")), "Nuevo troquelado")
        respuesta = self.client.post(reverse("troquelado"), datos)
        mapa = Mapa.objects.get(codigo="M2")
        self.assertRedirects(respuesta, reverse("mapa_detalle", args=[mapa.pk]))
        version = mapa.versiones.get()
        self.assertEqual(version.estado, "BORRADOR")
        self.assertEqual(self.client.post(reverse("version_publicar", args=[version.pk])).status_code, 403)
        self.client.force_login(self.calidad)
        self.client.post(reverse("version_publicar", args=[version.pk]))
        version.refresh_from_db()
        self.assertEqual(version.estado, "VIGENTE")
