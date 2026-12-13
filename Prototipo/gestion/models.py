import uuid
from decimal import Decimal

from django.contrib.auth.models import AbstractUser
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q


class Usuario(AbstractUser):
    EMPAQUE = "Empaque"
    PRODUCCION = "Producción"
    CALIDAD = "Calidad"
    ADMINISTRADOR = "Administrador"
    ROLES = [(r, r) for r in (EMPAQUE, PRODUCCION, CALIDAD, ADMINISTRADOR)]
    rol = models.CharField(max_length=20, choices=ROLES)
    nombre_completo = models.CharField(max_length=120)
    intentos_fallidos = models.PositiveSmallIntegerField(default=0)
    bloqueado_hasta = models.DateTimeField(null=True, blank=True)


class Mapa(models.Model):
    codigo = models.CharField(max_length=30, unique=True)
    referencia_producto = models.CharField(max_length=120)
    activo = models.BooleanField(default=True)

    def __str__(self):
        return f"{self.codigo} — {self.referencia_producto}"


def ruta_pdf(instance, filename):
    return f"mapas/{uuid.uuid4().hex}.pdf"

def ruta_imagen_carta(instance, filename):
    return f"cartas/imagenes/{uuid.uuid4().hex}"


class VersionMapa(models.Model):
    BORRADOR, VIGENTE, OBSOLETA = "BORRADOR", "VIGENTE", "OBSOLETA"
    ESTADOS = [(x, x.title()) for x in (BORRADOR, VIGENTE, OBSOLETA)]
    mapa = models.ForeignKey(Mapa, on_delete=models.PROTECT, related_name="versiones")
    numero = models.PositiveIntegerField()
    estado = models.CharField(max_length=10, choices=ESTADOS, default=BORRADOR)
    archivo_pdf = models.FileField(upload_to=ruta_pdf, max_length=255)
    hash_sha256 = models.CharField(max_length=64)
    pestana_mm = models.DecimalField(max_digits=7, decimal_places=2, null=True, validators=[MinValueValidator(Decimal("0.01")), MaxValueValidator(5000)], verbose_name="Pestaña del mapa (mm)")
    motivo_cambio = models.CharField(max_length=500)
    logo = models.CharField(max_length=255, blank=True)
    numerador_sugerido = models.PositiveIntegerField(null=True, blank=True, validators=[MinValueValidator(1)])
    numero_cajas = models.PositiveIntegerField(null=True, blank=True, validators=[MinValueValidator(1)])
    observaciones = models.TextField(blank=True, max_length=500)
    imagen_mapa = models.ImageField(upload_to=ruta_imagen_carta, null=True, blank=True, max_length=255)
    usuario = models.ForeignKey(Usuario, on_delete=models.PROTECT)
    fecha_creacion = models.DateTimeField(auto_now_add=True)
    fecha_publicacion = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["mapa", "numero"], name="version_numero_unico"),
            models.UniqueConstraint(fields=["mapa"], condition=Q(estado="VIGENTE"), name="una_version_vigente"),
            models.CheckConstraint(condition=Q(numero__gte=1), name="numero_version_positivo"),
            models.CheckConstraint(condition=Q(pestana_mm__isnull=True) | Q(pestana_mm__gt=0, pestana_mm__lte=5000), name="pestana_rango"),
        ]


class MedidaMapa(models.Model):
    version = models.ForeignKey(VersionMapa, on_delete=models.PROTECT, related_name="medidas")
    bloque = models.CharField(max_length=10, choices=[("TAPA", "Tapa"), ("BASE", "Base")])
    largo_mm = models.DecimalField(max_digits=7, decimal_places=2, validators=[MinValueValidator(Decimal("0.01")), MaxValueValidator(5000)])
    ancho_mm = models.DecimalField(max_digits=7, decimal_places=2, validators=[MinValueValidator(Decimal("0.01")), MaxValueValidator(5000)])
    alto_mm = models.DecimalField(max_digits=7, decimal_places=2, validators=[MinValueValidator(Decimal("0.01")), MaxValueValidator(5000)])
    cantidad = models.PositiveIntegerField(validators=[MinValueValidator(1)])

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["version", "bloque"], name="medida_bloque_unico"),
            models.CheckConstraint(condition=Q(largo_mm__gt=0, largo_mm__lte=5000, ancho_mm__gt=0, ancho_mm__lte=5000, alto_mm__gt=0, alto_mm__lte=5000, cantidad__gt=0), name="medida_rangos"),
        ]


class Pedido(models.Model):
    numero = models.CharField(max_length=20, unique=True)
    cliente = models.CharField(max_length=120)
    fecha_registro = models.DateTimeField(auto_now_add=True)
    fecha_entrega = models.DateField()
    estado = models.CharField(max_length=15, default="REGISTRADO")
    usuario = models.ForeignKey(Usuario, on_delete=models.PROTECT)


class DetallePedido(models.Model):
    pedido = models.ForeignKey(Pedido, on_delete=models.PROTECT, related_name="lineas")
    mapa = models.ForeignKey(Mapa, on_delete=models.PROTECT)
    cantidad = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    codigo_lote = models.CharField("lote de producción", max_length=30, unique=True, null=True, blank=True)
    turno = models.CharField(max_length=20, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["pedido", "mapa"], name="pedido_mapa_unico"),
            models.CheckConstraint(condition=Q(cantidad__gt=0), name="cantidad_pedido_positiva"),
        ]


class Lote(models.Model):
    codigo = models.CharField(max_length=30, unique=True)
    fecha = models.DateField()
    estado = models.CharField(max_length=12, blank=True, choices=[("Activo", "Activo"), ("Pendiente", "Pendiente"), ("Completado", "Completado")])
    observaciones = models.CharField(max_length=500, blank=True)
    registros = models.ManyToManyField(DetallePedido, blank=True, related_name="lotes", verbose_name="Registros de producción")

    def __str__(self):
        return self.codigo


class Carta(models.Model):
    numerador = models.PositiveIntegerField(unique=True, validators=[MinValueValidator(1)])
    pedido = models.ForeignKey(Pedido, on_delete=models.PROTECT)
    version = models.ForeignKey(VersionMapa, on_delete=models.PROTECT)
    lote = models.ForeignKey(Lote, on_delete=models.PROTECT)
    estado = models.CharField(max_length=10, default="BORRADOR")
    logo = models.CharField(max_length=255, blank=True)
    turno = models.CharField(max_length=20, blank=True)
    numero_cajas = models.PositiveIntegerField(null=True, blank=True, validators=[MinValueValidator(1)])
    observaciones = models.TextField(blank=True, max_length=500)
    imagen_mapa = models.ImageField(upload_to=ruta_imagen_carta, null=True, blank=True, max_length=255)
    medidas_carta = models.JSONField()
    fecha_emision = models.DateTimeField(null=True, blank=True)
    pdf_emitido = models.FileField(upload_to="cartas/", null=True, blank=True, max_length=255)
    usuario = models.ForeignKey(Usuario, on_delete=models.PROTECT)

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(numerador__gt=0), name="numerador_positivo")]


class Auditoria(models.Model):
    usuario = models.ForeignKey(Usuario, null=True, on_delete=models.PROTECT)
    accion = models.CharField(max_length=30)
    entidad = models.CharField(max_length=30)
    id_registro = models.BigIntegerField(null=True)
    valor_anterior = models.JSONField(null=True)
    valor_nuevo = models.JSONField(null=True)
    fecha = models.DateTimeField(auto_now_add=True)
    ip = models.GenericIPAddressField(null=True)

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValueError("La auditoría no se puede modificar.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("La auditoría no se puede eliminar.")
