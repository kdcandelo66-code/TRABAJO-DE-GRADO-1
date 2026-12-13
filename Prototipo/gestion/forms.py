from django import forms
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import UploadedFile
from django.forms import inlineformset_factory
from django.utils import timezone
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from .models import Carta, DetallePedido, Lote, Mapa, MedidaMapa, Pedido, Usuario, VersionMapa


class PedidoForm(forms.ModelForm):
    class Meta:
        model = Pedido
        fields = ["numero", "cliente", "fecha_entrega"]
        widgets = {"fecha_entrega": forms.DateInput(attrs={"type": "date"})}

    def clean_fecha_entrega(self):
        fecha = self.cleaned_data["fecha_entrega"]
        if fecha < timezone.localdate():
            raise ValidationError("La fecha de entrega no puede ser anterior a hoy.")
        return fecha


class ArchivoProduccionForm(forms.Form):
    numero = forms.CharField(label="Número real del pedido", max_length=20)
    archivo = forms.FileField(label="Archivo de producción", widget=forms.ClearableFileInput(attrs={"accept": ".csv,.xlsx,.xls,.pdf"}))

    def clean_archivo(self):
        archivo = self.cleaned_data["archivo"]
        if archivo.size > 10 * 1024 * 1024:
            raise ValidationError("El archivo no puede superar 10 MB.")
        if archivo.name.rsplit(".", 1)[-1].lower() not in ("csv", "xlsx", "xls", "pdf"):
            raise ValidationError("Seleccione un archivo CSV, XLSX, XLS o PDF.")
        return archivo


LineasPedido = inlineformset_factory(Pedido, DetallePedido, fields=["mapa", "cantidad", "codigo_lote", "turno"], extra=1, min_num=1, validate_min=True, can_delete=False)


class MapaForm(forms.ModelForm):
    class Meta:
        model = Mapa
        fields = ["codigo", "referencia_producto"]
        labels = {"codigo": "Referencia", "referencia_producto": "Nombre del mueble"}


class VersionForm(forms.ModelForm):
    pestana_mm = forms.DecimalField(label="Pestaña del mapa (mm)", min_value=0.01, max_value=5000, decimal_places=2, max_digits=7)

    class Meta:
        model = VersionMapa
        fields = ["archivo_pdf", "motivo_cambio", "pestana_mm", "logo", "numerador_sugerido", "numero_cajas", "observaciones", "imagen_mapa"]
        widgets = {
            "archivo_pdf": forms.ClearableFileInput(attrs={"accept": "application/pdf"}),
            "imagen_mapa": forms.FileInput(attrs={"accept": "image/png,image/jpeg"}),
            "observaciones": forms.Textarea(attrs={"rows": 3}),
        }

    def clean_motivo_cambio(self):
        motivo = self.cleaned_data["motivo_cambio"].strip()
        if len(motivo) < 10:
            raise ValidationError("El motivo debe tener al menos 10 caracteres.")
        return motivo

    def clean_archivo_pdf(self):
        archivo = self.cleaned_data["archivo_pdf"]
        if not isinstance(archivo, UploadedFile):
            return archivo
        if archivo.size > 10 * 1024 * 1024:
            raise ValidationError("El PDF no puede superar 10 MB.")
        if not archivo.name.lower().endswith(".pdf") or archivo.read(5) != b"%PDF-":
            raise ValidationError("Archivo no válido: seleccione un PDF.")
        archivo.seek(0)
        try:
            documento = PdfReader(archivo)
            if documento.is_encrypted or len(documento.pages) == 0:
                raise ValidationError("El PDF debe contener páginas y no estar protegido con contraseña.")
        except (PdfReadError, ValueError, EOFError) as error:
            raise ValidationError("Archivo PDF dañado o no válido.") from error
        finally:
            archivo.seek(0)
        return archivo

    def clean_imagen_mapa(self):
        imagen = self.cleaned_data.get("imagen_mapa")
        if isinstance(imagen, UploadedFile):
            if imagen.size > 10 * 1024 * 1024:
                raise ValidationError("La imagen no puede superar 10 MB.")
            if imagen.image.format not in ("PNG", "JPEG"):
                raise ValidationError("La imagen debe ser PNG o JPEG.")
        return imagen


class MedidaForm(forms.ModelForm):
    class Meta:
        model = MedidaMapa
        fields = ["largo_mm", "ancho_mm", "alto_mm", "cantidad"]


class LoteForm(forms.ModelForm):
    class Meta:
        model = Lote
        fields = ["codigo", "estado", "fecha", "registros", "observaciones"]
        widgets = {"fecha": forms.DateInput(attrs={"type": "date"}), "registros": forms.CheckboxSelectMultiple}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["estado"].required = True
        self.fields["registros"].queryset = DetallePedido.objects.select_related("pedido", "mapa").order_by("pedido__numero", "mapa__codigo")
        self.fields["registros"].label_from_instance = lambda linea: f"{linea.codigo_lote or 'Sin lote'} · {linea.mapa.codigo}: {linea.mapa.referencia_producto} · Pedido {linea.pedido.numero}"
        if self.instance.pk and self.instance.carta_set.exists():
            self.fields["codigo"].disabled = True


class CartaForm(forms.ModelForm):
    pestana = forms.DecimalField(min_value=0.01, max_value=5000, decimal_places=2, max_digits=7, label="Pestaña del mapa (mm)")
    tapa_largo = forms.DecimalField(min_value=0.01, max_value=5000, decimal_places=2, max_digits=7, label="Tapa: largo (mm)")
    tapa_ancho = forms.DecimalField(min_value=0.01, max_value=5000, decimal_places=2, max_digits=7, label="Tapa: ancho (mm)")
    tapa_alto = forms.DecimalField(min_value=0.01, max_value=5000, decimal_places=2, max_digits=7, label="Tapa: alto (mm)")
    base_largo = forms.DecimalField(min_value=0.01, max_value=5000, decimal_places=2, max_digits=7, label="Base: largo (mm)")
    base_ancho = forms.DecimalField(min_value=0.01, max_value=5000, decimal_places=2, max_digits=7, label="Base: ancho (mm)")
    base_alto = forms.DecimalField(min_value=0.01, max_value=5000, decimal_places=2, max_digits=7, label="Base: alto (mm)")

    class Meta:
        model = Carta
        fields = ["numerador", "lote", "logo", "turno", "numero_cajas", "observaciones", "imagen_mapa"]
        widgets = {"imagen_mapa": forms.FileInput(attrs={"accept": "image/png,image/jpeg"}), "observaciones": forms.Textarea(attrs={"rows": 3})}

    def clean_imagen_mapa(self):
        imagen = self.cleaned_data.get("imagen_mapa")
        if isinstance(imagen, UploadedFile):
            if imagen.size > 10 * 1024 * 1024:
                raise ValidationError("La imagen no puede superar 10 MB.")
            if imagen.image.format not in ("PNG", "JPEG"):
                raise ValidationError("La imagen debe ser PNG o JPEG.")
        return imagen


class UsuarioForm(forms.ModelForm):
    contrasena = forms.CharField(label="Contraseña", widget=forms.PasswordInput, required=False, help_text="Mínimo 10 caracteres, con mayúscula, minúscula y dígito.")

    class Meta:
        model = Usuario
        fields = ["username", "nombre_completo", "rol", "is_active"]

    def clean_username(self):
        usuario = self.cleaned_data["username"]
        if len(usuario) > 50:
            raise ValidationError("El usuario no puede superar 50 caracteres.")
        return usuario

    def clean_contrasena(self):
        clave = self.cleaned_data["contrasena"]
        if not self.instance.pk and not clave:
            raise ValidationError("La contraseña es obligatoria.")
        if clave:
            validate_password(clave, self.instance)
        return clave

    def save(self, commit=True):
        usuario = super().save(commit=False)
        if self.cleaned_data["contrasena"]:
            usuario.set_password(self.cleaned_data["contrasena"])
        if commit:
            usuario.save()
        return usuario
