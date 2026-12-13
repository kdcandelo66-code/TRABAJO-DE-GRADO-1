from datetime import timedelta
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.core.files.base import ContentFile
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Max, Q
from django.http import FileResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.views.decorators.clickjacking import xframe_options_sameorigin

from .auditoria import registrar
from .forms import ArchivoProduccionForm, CartaForm, LineasPedido, LoteForm, MapaForm, MedidaForm, PedidoForm, UsuarioForm, VersionForm
from .importacion import leer_archivo, normalizar
from .models import Auditoria, Carta, DetallePedido, Lote, Mapa, MedidaMapa, Pedido, Usuario, VersionMapa
from .seguridad import roles
from .servicios import borrar_archivos_version, formulas_html, guardar_borrador_version, huella, pdf_carta, publicar_version

E, P, C, A = Usuario.EMPAQUE, Usuario.PRODUCCION, Usuario.CALIDAD, Usuario.ADMINISTRADOR


def ingresar(request):
    if request.user.is_authenticated:
        return redirect("inicio")
    if request.method == "POST":
        nombre = request.POST.get("usuario", "").strip()
        clave = request.POST.get("contrasena", "")
        with transaction.atomic():
            usuario = Usuario.objects.select_for_update().filter(username=nombre).first()
            bloqueado = usuario and usuario.bloqueado_hasta and usuario.bloqueado_hasta > timezone.now()
            autenticado = authenticate(request, username=nombre, password=clave)
            if bloqueado:
                registrar(request, "INGRESO_BLOQUEADO", "usuario", usuario.pk)
                messages.error(request, "Cuenta bloqueada por 15 minutos.")
            elif autenticado:
                usuario.intentos_fallidos = 0
                usuario.bloqueado_hasta = None
                usuario.save(update_fields=["intentos_fallidos", "bloqueado_hasta"])
                login(request, usuario)
                registrar(request, "INICIAR_SESION", "usuario", usuario.pk)
                return redirect("inicio")
            else:
                if usuario:
                    if usuario.bloqueado_hasta and usuario.bloqueado_hasta <= timezone.now():
                        usuario.intentos_fallidos = 0
                        usuario.bloqueado_hasta = None
                    usuario.intentos_fallidos += 1
                    if usuario.intentos_fallidos >= 5:
                        usuario.bloqueado_hasta = timezone.now() + timedelta(minutes=15)
                    usuario.save(update_fields=["intentos_fallidos", "bloqueado_hasta"])
                registrar(request, "INGRESO_FALLIDO", "usuario", usuario.pk if usuario else None)
                messages.error(request, "Usuario o contraseña incorrectos.")
    return render(request, "ingresar.html")


@roles(E, P, C, A)
@require_POST
def salir(request):
    registrar(request, "CERRAR_SESION", "usuario", request.user.pk)
    logout(request)
    return redirect("ingresar")


@roles(E, P, C, A)
def inicio(request):
    return render(request, "inicio.html")


@roles(E, P, C)
def pedidos(request):
    consulta = request.GET.get("q", "").strip()
    cliente = request.GET.get("cliente", "").strip()
    turno = request.GET.get("turno", "").strip()
    fecha = request.GET.get("fecha", "").strip()
    registros = DetallePedido.objects.select_related("pedido", "mapa").filter(
        Q(codigo_lote__icontains=consulta) | Q(mapa__codigo__icontains=consulta) |
        Q(mapa__referencia_producto__icontains=consulta) | Q(pedido__cliente__icontains=consulta) |
        Q(pedido__numero__icontains=consulta)
    )
    if cliente:
        registros = registros.filter(pedido__cliente=cliente)
    if turno:
        registros = registros.filter(turno=turno)
    if fecha:
        from datetime import date
        try:
            registros = registros.filter(pedido__fecha_entrega=date.fromisoformat(fecha))
        except ValueError:
            messages.error(request, "La fecha de entrega no es válida.")
            registros = registros.none()
    registros = registros.order_by("-pedido__fecha_registro", "pk")
    return render(request, "pedidos.html", {
        "pagina": Paginator(registros, 20).get_page(request.GET.get("pagina")),
        "clientes": Pedido.objects.order_by("cliente").values_list("cliente", flat=True).distinct(),
        "turnos": DetallePedido.objects.exclude(turno="").order_by("turno").values_list("turno", flat=True).distinct(),
        "lotes": Lote.objects.order_by("codigo"),
    })


@roles(E, P)
def pedido_nuevo(request):
    pedido = Pedido(usuario=request.user)
    form = PedidoForm(request.POST or None, instance=pedido)
    lineas = LineasPedido(request.POST or None, instance=pedido)
    if request.method == "POST" and form.is_valid() and lineas.is_valid():
        with transaction.atomic():
            pedido = form.save()
            lineas.instance = pedido
            detalles = lineas.save()
            registrar(request, "CREAR_PEDIDO", "pedido", pedido.pk, nuevo=datos_pedido(pedido))
        if any(not x.mapa.versiones.filter(estado=VersionMapa.VIGENTE).exists() for x in detalles):
            messages.warning(request, "La línea no tiene mapa vigente; contacte a Calidad.")
        messages.success(request, "Pedido registrado.")
        return redirect("pedidos")
    return render(request, "formulario.html", {"titulo": "Nuevo pedido", "form": form, "formset": lineas})


def datos_pedido(pedido):
    return {"numero": pedido.numero, "cliente": pedido.cliente, "fecha_entrega": str(pedido.fecha_entrega),
            "lineas": list(pedido.lineas.values("mapa_id", "cantidad", "codigo_lote", "turno").order_by("pk"))}


@roles(E, P)
def pedido_editar(request, pk):
    pedido = get_object_or_404(Pedido, pk=pk)
    if Carta.objects.filter(pedido=pedido).exists():
        messages.error(request, "No se puede editar un pedido que ya tiene cartas; se conserva su trazabilidad.")
        return redirect("pedidos")
    form = PedidoForm(request.POST or None, instance=pedido)
    lineas = LineasPedido(request.POST or None, instance=pedido)
    if request.method == "POST" and form.is_valid() and lineas.is_valid():
        with transaction.atomic():
            anterior_pedido = Pedido.objects.select_for_update().get(pk=pk)
            if Carta.objects.filter(pedido_id=pk).exists():
                messages.error(request, "El pedido ya tiene cartas y no se puede editar.")
                return redirect("pedidos")
            anterior = datos_pedido(anterior_pedido)
            pedido = form.save()
            lineas.instance = pedido
            lineas.save()
            registrar(request, "EDITAR_PEDIDO", "pedido", pk, anterior=anterior, nuevo=datos_pedido(pedido))
        messages.success(request, "Pedido actualizado.")
        return redirect("pedidos")
    return render(request, "formulario.html", {"titulo": "Editar pedido", "form": form, "formset": lineas})


@roles(E, P)
def cargar_archivo(request):
    form = ArchivoProduccionForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        try:
            registros = leer_archivo(form.cleaned_data["archivo"])
            numero = form.cleaned_data["numero"].strip()
            formulario = PedidoForm({"numero": numero, "cliente": registros[0]["cliente"], "fecha_entrega": registros[0]["fecha"]})
            if not formulario.is_valid():
                raise ValidationError("Número de pedido, cliente o fecha no válidos; compruebe que el pedido no exista.")
            mapas = {}
            for mapa in Mapa.objects.filter(activo=True):
                mapas.setdefault(normalizar(mapa.codigo), []).append(mapa)
            lotes_existentes = {normalizar(c) for c in DetallePedido.objects.exclude(codigo_lote__isnull=True).values_list("codigo_lote", flat=True)}
            lotes_archivo, referencias = set(), set()
            lineas = []
            for i, registro in enumerate(registros, 1):
                clave_lote = normalizar(registro["lote"])
                clave_ref = normalizar(registro["ref"])
                encontrados = mapas.get(clave_ref, [])
                if clave_lote in lotes_existentes or clave_lote in lotes_archivo:
                    raise ValidationError(f"Registro {i}: el lote ya existe o está repetido. No se importó el archivo.")
                if clave_ref in referencias:
                    raise ValidationError(f"Registro {i}: una referencia está repetida en el pedido.")
                if len(encontrados) != 1:
                    raise ValidationError(f"Registro {i}: la referencia no corresponde a un único mapa activo. Registre el mapa antes de importar. No se importó ningún registro.")
                mapa = encontrados[0]
                if normalizar(mapa.referencia_producto) != normalizar(registro["nombre"]):
                    raise ValidationError(f"Registro {i}: el nombre del mueble no coincide con la referencia registrada.")
                lotes_archivo.add(clave_lote)
                referencias.add(clave_ref)
                lineas.append(DetallePedido(mapa=mapa, cantidad=registro["cantidad"], codigo_lote=registro["lote"], turno=registro["turno"]))
            with transaction.atomic():
                pedido = formulario.save(commit=False)
                pedido.usuario = request.user
                pedido.save()
                for linea in lineas:
                    linea.pedido = pedido
                DetallePedido.objects.bulk_create(lineas)
                registrar(request, "IMPORTAR_PEDIDO", "pedido", pedido.pk, nuevo=datos_pedido(pedido))
            if any(not l.mapa.versiones.filter(estado=VersionMapa.VIGENTE).exists() for l in lineas):
                messages.warning(request, "Algunas referencias no tienen versión vigente; contacte a Calidad.")
            messages.success(request, f"Se importaron {len(lineas)} registros en el pedido {pedido.numero}.")
            return redirect("pedidos")
        except ValidationError as error:
            form.add_error(None, error)
        except IntegrityError:
            form.add_error(None, "El número de pedido o un lote ya existe. No se importó ningún registro.")
    return render(request, "cargar_archivo.html", {"form": form})


@roles(E, P, C, A)
def mapas(request):
    consulta = request.GET.get("q", "").strip()
    estado = request.GET.get("estado", "")
    cliente = request.GET.get("cliente", "").strip()
    registros = Mapa.objects.filter(activo=True).filter(Q(codigo__icontains=consulta) | Q(referencia_producto__icontains=consulta))
    if cliente:
        registros = registros.filter(detallepedido__pedido__cliente=cliente)
    if estado in dict(VersionMapa.ESTADOS):
        registros = registros.filter(versiones__estado=estado)
    registros = registros.distinct().order_by("codigo")
    return render(request, "mapas.html", {"pagina": Paginator(registros, 20).get_page(request.GET.get("pagina")), "consulta": consulta, "estado": estado, "estados": VersionMapa.ESTADOS,
                                         "clientes": Pedido.objects.order_by("cliente").values_list("cliente", flat=True).distinct(), "cliente": cliente})


@roles(E, C)
def mapa_nuevo(request):
    form = MapaForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            mapa = form.save()
            registrar(request, "CREAR_MAPA", "mapa", mapa.pk, nuevo={"codigo": mapa.codigo, "referencia": mapa.referencia_producto})
        messages.success(request, "Mapa registrado. Cree una versión.")
        return redirect("version_nueva", pk=mapa.pk)
    return render(request, "formulario.html", {"titulo": "Nuevo mapa", "form": form})


@roles(E, P, C, A)
def mapa_detalle(request, pk):
    mapa = get_object_or_404(Mapa, pk=pk, activo=True)
    versiones = mapa.versiones.order_by("-numero")
    if request.user.rol == E:
        versiones = versiones.filter(Q(estado=VersionMapa.VIGENTE) | Q(estado=VersionMapa.BORRADOR, usuario=request.user))
    return render(request, "mapa_detalle.html", {"mapa": mapa, "versiones": versiones, "tiene_vigente": mapa.versiones.filter(estado=VersionMapa.VIGENTE).exists()})


@roles(E, C)
def version_nueva(request, pk):
    mapa = get_object_or_404(Mapa, pk=pk, activo=True)
    form = VersionForm(request.POST or None, request.FILES or None)
    tapa = MedidaForm(request.POST or None, prefix="tapa")
    base = MedidaForm(request.POST or None, prefix="base")
    if request.method == "POST" and form.is_valid() and tapa.is_valid() and base.is_valid():
        guardar_borrador_version(request, mapa, form, tapa, base)
        messages.success(request, "Versión guardada en borrador.")
        return redirect("mapa_detalle", pk=mapa.pk)
    return render(request, "formulario.html", {"titulo": f"Nueva versión: {mapa.codigo}", "form": form, "tapa": tapa, "base": base})


@roles(E, C)
def troquelado(request):
    mapa_form = MapaForm(request.POST or None, prefix="mapa")
    form = VersionForm(request.POST or None, request.FILES or None)
    tapa = MedidaForm(request.POST or None, prefix="tapa")
    base = MedidaForm(request.POST or None, prefix="base")
    if request.method == "POST" and mapa_form.is_valid() and form.is_valid() and tapa.is_valid() and base.is_valid():
        version = None
        try:
            with transaction.atomic():
                mapa = mapa_form.save()
                registrar(request, "CREAR_MAPA", "mapa", mapa.pk, nuevo={"codigo": mapa.codigo, "referencia": mapa.referencia_producto})
                version = guardar_borrador_version(request, mapa, form, tapa, base)
        except Exception:
            if version:
                borrar_archivos_version(version)
            raise
        messages.success(request, "Troquelado guardado en borrador. Calidad debe publicar la versión.")
        return redirect("mapa_detalle", pk=mapa.pk)
    return render(request, "formulario.html", {"titulo": "Formulario Troquelado", "mapa_form": mapa_form, "form": form, "tapa": tapa, "base": base})


@roles(E, C)
def version_editar(request, pk):
    version = get_object_or_404(VersionMapa.objects.select_related("mapa"), pk=pk, estado=VersionMapa.BORRADOR)
    if request.user.rol == E and version.usuario_id != request.user.pk:
        registrar(request, "ACCESO_DENEGADO", "version", version.pk)
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied
    tapa_actual = get_object_or_404(MedidaMapa, version=version, bloque="TAPA")
    base_actual = get_object_or_404(MedidaMapa, version=version, bloque="BASE")
    form = VersionForm(request.POST or None, request.FILES or None, instance=version)
    tapa = MedidaForm(request.POST or None, instance=tapa_actual, prefix="tapa")
    base = MedidaForm(request.POST or None, instance=base_actual, prefix="base")
    if request.method == "POST" and form.is_valid() and tapa.is_valid() and base.is_valid():
        nuevo_archivo = request.FILES.get("archivo_pdf")
        nueva_imagen = request.FILES.get("imagen_mapa")
        nombre_nuevo = None
        imagen_nueva = None
        try:
            with transaction.atomic():
                bloqueada = VersionMapa.objects.select_for_update().get(pk=pk)
                if bloqueada.estado != VersionMapa.BORRADOR:
                    messages.error(request, "La versión ya no está en borrador.")
                    return redirect("mapa_detalle", pk=version.mapa_id)
                anterior = {
                    "motivo": bloqueada.motivo_cambio, "sha256": bloqueada.hash_sha256, "pestana_mm": str(bloqueada.pestana_mm),
                    "logo": bloqueada.logo, "numerador_sugerido": bloqueada.numerador_sugerido,
                    "numero_cajas": bloqueada.numero_cajas, "observaciones": bloqueada.observaciones,
                    "imagen_mapa": bloqueada.imagen_mapa.name if bloqueada.imagen_mapa else None,
                    "medidas": list(bloqueada.medidas.values("bloque", "largo_mm", "ancho_mm", "alto_mm", "cantidad")),
                }
                for medida in anterior["medidas"]:
                    for campo in ("largo_mm", "ancho_mm", "alto_mm"):
                        medida[campo] = str(medida[campo])
                bloqueada.motivo_cambio = form.cleaned_data["motivo_cambio"]
                bloqueada.pestana_mm = form.cleaned_data["pestana_mm"]
                for campo in ("logo", "numerador_sugerido", "numero_cajas", "observaciones"):
                    setattr(bloqueada, campo, form.cleaned_data[campo])
                if nuevo_archivo:
                    bloqueada.hash_sha256 = huella(nuevo_archivo)
                    bloqueada.archivo_pdf = nuevo_archivo
                if nueva_imagen:
                    bloqueada.imagen_mapa = nueva_imagen
                bloqueada.save()
                if nuevo_archivo:
                    nombre_nuevo = bloqueada.archivo_pdf.name
                if nueva_imagen:
                    imagen_nueva = bloqueada.imagen_mapa.name
                for formulario in (tapa, base):
                    formulario.save()
                nuevo = {
                    "motivo": bloqueada.motivo_cambio, "sha256": bloqueada.hash_sha256, "pestana_mm": str(bloqueada.pestana_mm),
                    "logo": bloqueada.logo, "numerador_sugerido": bloqueada.numerador_sugerido,
                    "numero_cajas": bloqueada.numero_cajas, "observaciones": bloqueada.observaciones,
                    "imagen_mapa": bloqueada.imagen_mapa.name if bloqueada.imagen_mapa else None,
                    "medidas": [{k: str(v) for k, v in formulario.cleaned_data.items()} for formulario in (tapa, base)],
                }
                registrar(request, "EDITAR_VERSION", "version", pk, anterior=anterior, nuevo=nuevo)
        except Exception:
            if nombre_nuevo:
                version.archivo_pdf.storage.delete(nombre_nuevo)
            if imagen_nueva:
                version.imagen_mapa.storage.delete(imagen_nueva)
            raise
        messages.success(request, "Borrador actualizado.")
        return redirect("mapa_detalle", pk=version.mapa_id)
    return render(request, "formulario.html", {"titulo": f"Editar versión {version.numero}: {version.mapa.codigo}", "form": form, "tapa": tapa, "base": base})


@roles(C)
@require_POST
def version_publicar(request, pk):
    version = get_object_or_404(VersionMapa, pk=pk)
    try:
        publicar_version(request, pk)
        messages.success(request, "Versión publicada.")
    except ValueError as error:
        messages.error(request, str(error))
    return redirect("mapa_detalle", pk=version.mapa_id)


@roles(E, P, C, A)
def version_pdf(request, pk):
    version = get_object_or_404(VersionMapa, pk=pk)
    if request.user.rol == E and not (version.estado == VersionMapa.VIGENTE or (version.estado == VersionMapa.BORRADOR and version.usuario_id == request.user.pk)):
        from django.core.exceptions import PermissionDenied
        registrar(request, "ACCESO_DENEGADO", "version", version.pk)
        raise PermissionDenied
    archivo = version.archivo_pdf.open("rb")
    if huella(archivo) != version.hash_sha256:
        archivo.close()
        raise ValueError("El PDF no coincide con su huella de integridad.")
    return FileResponse(archivo, content_type="application/pdf", as_attachment=True, filename=f"mapa-{version.pk}.pdf")


@roles(E)
def lote_nuevo(request):
    form = LoteForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            lote = form.save()
            registrar(request, "CREAR_LOTE", "lote", lote.pk, nuevo=datos_lote(lote))
        messages.success(request, "Lote registrado.")
        return redirect("lotes")
    return render(request, "formulario.html", {"titulo": "Nuevo lote", "form": form})


def datos_lote(lote):
    return {"codigo": lote.codigo, "fecha": str(lote.fecha), "estado": lote.estado,
            "observaciones": lote.observaciones, "registros": list(lote.registros.values_list("pk", flat=True).order_by("pk"))}


@roles(E)
def lotes(request):
    consulta = request.GET.get("q", "").strip()
    estado = request.GET.get("estado", "").strip()
    registros = Lote.objects.filter(Q(codigo__icontains=consulta) | Q(observaciones__icontains=consulta) |
                                   Q(registros__codigo_lote__icontains=consulta)).distinct()
    if estado in ("Activo", "Pendiente", "Completado"):
        registros = registros.filter(estado=estado)
    registros = registros.prefetch_related("registros").order_by("-fecha", "codigo")
    return render(request, "lotes.html", {"pagina": Paginator(registros, 20).get_page(request.GET.get("pagina")), "consulta": consulta, "estado": estado})


@roles(E)
def lote_detalle(request, pk):
    lote = get_object_or_404(Lote.objects.prefetch_related("registros__mapa", "registros__pedido"), pk=pk)
    return render(request, "lote_detalle.html", {"lote": lote})


@roles(E)
def lote_editar(request, pk):
    lote = get_object_or_404(Lote, pk=pk)
    form = LoteForm(request.POST or None, instance=lote)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            anterior_lote = Lote.objects.select_for_update().get(pk=pk)
            anterior = datos_lote(anterior_lote)
            if anterior_lote.carta_set.exists() and form.cleaned_data["codigo"] != anterior_lote.codigo:
                form.add_error("codigo", "No se puede cambiar el código de un lote con cartas.")
                return render(request, "formulario.html", {"titulo": "Editar lote", "form": form})
            seleccionados = {r.pk for r in form.cleaned_data["registros"]}
            retirados = anterior_lote.registros.exclude(pk__in=seleccionados).select_related("pedido", "mapa")
            for registro in retirados:
                if Carta.objects.filter(lote_id=pk, pedido_id=registro.pedido_id, version__mapa_id=registro.mapa_id).exists():
                    form.add_error("registros", "No se puede retirar un registro que ya tiene una carta en este lote.")
                    return render(request, "formulario.html", {"titulo": "Editar lote", "form": form})
            lote = form.save()
            registrar(request, "EDITAR_LOTE", "lote", pk, anterior=anterior, nuevo=datos_lote(lote))
        messages.success(request, "Lote actualizado.")
        return redirect("lotes")
    return render(request, "formulario.html", {"titulo": "Editar lote", "form": form})


@roles(E)
def cartas(request):
    consulta = request.GET.get("q", "").strip()
    registros = Carta.objects.select_related("pedido", "version__mapa", "lote").filter(
        Q(lote__codigo__icontains=consulta) | Q(pedido__numero__icontains=consulta) |
        Q(version__mapa__codigo__icontains=consulta) | Q(pedido__lineas__codigo_lote__icontains=consulta)
    ).distinct().order_by("-id")
    return render(request, "cartas.html", {"cartas": registros, "consulta": consulta})


@roles(E)
@require_POST
def carta_nueva(request, linea_id):
    linea = get_object_or_404(DetallePedido.objects.select_related("pedido", "mapa"), pk=linea_id)
    lote_id = request.POST.get("lote", "")
    lote = Lote.objects.filter(pk=int(lote_id)).first() if lote_id.isdecimal() and len(lote_id) < 19 else None
    if not lote:
        messages.error(request, "Seleccione un lote existente.")
        return redirect("cartas")
    with transaction.atomic():
        Pedido.objects.select_for_update().get(pk=linea.pedido_id)
        linea = DetallePedido.objects.select_related("pedido", "mapa").get(pk=linea_id)
        mapa = Mapa.objects.select_for_update().get(pk=linea.mapa_id)
        lote = Lote.objects.select_for_update().get(pk=lote.pk)
        version = mapa.versiones.filter(estado=VersionMapa.VIGENTE).first()
        if not version:
            messages.error(request, "La línea no tiene mapa vigente.")
            return redirect("pedidos")
        medidas = {m.bloque: m for m in version.medidas.all()}
        valores = {f"{bloque.lower()}_{campo}": str(getattr(medidas[bloque], f"{campo}_mm")) for bloque in ("TAPA", "BASE") for campo in ("largo", "ancho", "alto")}
        if version.pestana_mm is None:
            messages.error(request, "La versión no tiene registrada la pestaña del mapa.")
            return redirect("pedidos")
        valores["pestana"] = str(version.pestana_mm)
        valores["formulas"] = formulas_html(valores)
        if lote.registros.exists() and not lote.registros.filter(pk=linea.pk).exists():
            messages.error(request, "El registro no pertenece al lote seleccionado.")
            return redirect("pedidos")
        carta = Carta(pedido=linea.pedido, version=version, lote=lote, usuario=request.user, medidas_carta=valores,
                      logo=version.logo, numero_cajas=version.numero_cajas, observaciones=version.observaciones,
                      imagen_mapa=version.imagen_mapa.name if version.imagen_mapa else None,
                      turno=linea.turno)
        try:
            with transaction.atomic():
                carta.numerador = version.numerador_sugerido or (Carta.objects.aggregate(n=Max("numerador"))["n"] or 0) + 1
                carta.save()
        except IntegrityError:
            messages.error(request, "El numerador ya existe. Cree una nueva versión con otro numerador sugerido o déjelo vacío.")
            return redirect("pedidos")
        registrar(request, "CREAR_CARTA", "carta", carta.pk, nuevo={"numerador": carta.numerador, "version": version.pk, "medidas": valores})
    return redirect("carta_editar", pk=carta.pk)


@roles(E)
def carta_editar(request, pk):
    carta = get_object_or_404(Carta.objects.select_related("version__mapa", "pedido", "lote"), pk=pk)
    if carta.estado != "BORRADOR":
        return render(request, "carta_detalle.html", {"carta": carta})
    inicial = {k: v for k, v in carta.medidas_carta.items() if k != "formulas"}
    form = CartaForm(request.POST or None, request.FILES or None, instance=carta, initial=inicial)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            bloqueada = Carta.objects.select_for_update().get(pk=pk)
            if bloqueada.estado != "BORRADOR":
                messages.error(request, "La carta ya no está en borrador.")
                return redirect("carta_editar", pk=pk)
            lote = Lote.objects.select_for_update().get(pk=form.cleaned_data["lote"].pk)
            if lote.registros.exists() and not lote.registros.filter(pedido_id=carta.pedido_id, mapa_id=carta.version.mapa_id).exists():
                form.add_error("lote", "El registro no pertenece al lote seleccionado.")
                return render(request, "carta_editar.html", {"carta": bloqueada, "form": form})
            anterior = {"numerador": bloqueada.numerador, "lote": bloqueada.lote_id, "logo": bloqueada.logo, "turno": bloqueada.turno, "numero_cajas": bloqueada.numero_cajas, "observaciones": bloqueada.observaciones, "imagen_mapa": bloqueada.imagen_mapa.name if bloqueada.imagen_mapa else None, "medidas": bloqueada.medidas_carta}
            carta = form.save(commit=False)
            valores = {k: str(form.cleaned_data[k]) for k in inicial}
            valores["formulas"] = formulas_html(valores)
            carta.medidas_carta = valores
            carta.save()
            registrar(request, "EDITAR_CARTA", "carta", carta.pk, anterior=anterior,
                      nuevo={"numerador": carta.numerador, "lote": carta.lote_id, "logo": carta.logo, "turno": carta.turno, "numero_cajas": carta.numero_cajas, "observaciones": carta.observaciones, "imagen_mapa": carta.imagen_mapa.name if carta.imagen_mapa else None, "medidas": valores})
        messages.success(request, "Carta guardada en borrador.")
        return redirect("carta_editar", pk=pk)
    return render(request, "carta_editar.html", {"carta": carta, "form": form})


@roles(E)
@require_POST
def carta_emitir(request, pk):
    import uuid
    nombre_pdf = None
    try:
        with transaction.atomic():
            carta = get_object_or_404(Carta.objects.select_for_update().select_related("pedido", "version__mapa", "lote"), pk=pk)
            mapa = Mapa.objects.select_for_update().get(pk=carta.version.mapa_id)
            if carta.estado != "BORRADOR" or not mapa.versiones.filter(pk=carta.version_id, estado=VersionMapa.VIGENTE).exists():
                messages.error(request, "La carta debe estar en borrador y usar la versión vigente.")
                return redirect("carta_editar", pk=pk)
            contenido = pdf_carta(carta)
            carta.pdf_emitido.save(f"{uuid.uuid4().hex}.pdf", ContentFile(contenido.getvalue()), save=False)
            nombre_pdf = carta.pdf_emitido.name
            carta.estado = "EMITIDA"
            carta.fecha_emision = timezone.now()
            carta.save(update_fields=["estado", "fecha_emision", "pdf_emitido"])
            carta.pedido.estado = "CON_CARTA"
            carta.pedido.save(update_fields=["estado"])
            originales = {f"{medida.bloque.lower()}_{campo}": str(getattr(medida, f"{campo}_mm")) for medida in carta.version.medidas.all() for campo in ("largo", "ancho", "alto")}
            originales["pestana"] = str(carta.version.pestana_mm)
            diferencias = {campo: {"mapa": valor, "carta": carta.medidas_carta[campo]}
                           for campo, valor in originales.items()
                           if Decimal(valor) != Decimal(carta.medidas_carta[campo])}
            registrar(request, "EMITIR_CARTA", "carta", carta.pk,
                      anterior={"estado": "BORRADOR"}, nuevo={"estado": "EMITIDA", "medidas": carta.medidas_carta, "version": carta.version_id, "diferencias": diferencias})
    except Exception:
        if nombre_pdf:
            carta.pdf_emitido.storage.delete(nombre_pdf)
        raise
    messages.success(request, "Carta emitida correctamente.")
    return redirect("carta_editar", pk=pk)


@roles(E)
@require_POST
def carta_anular(request, pk):
    with transaction.atomic():
        carta = get_object_or_404(Carta.objects.select_for_update(), pk=pk)
        if carta.estado != "EMITIDA":
            messages.error(request, "Solo se pueden anular cartas emitidas.")
        else:
            carta.estado = "ANULADA"
            carta.save(update_fields=["estado"])
            registrar(request, "ANULAR_CARTA", "carta", pk, anterior={"estado": "EMITIDA"}, nuevo={"estado": "ANULADA"})
            messages.success(request, "Carta anulada.")
    return redirect("carta_editar", pk=pk)


@roles(E)
def carta_pdf(request, pk):
    carta = get_object_or_404(Carta.objects.select_related("pedido", "version__mapa", "lote"), pk=pk, estado="EMITIDA")
    if not carta.pdf_emitido:
        messages.error(request, "Esta carta fue emitida antes de almacenar PDF y no dispone de un archivo original.")
        return redirect("carta_editar", pk=pk)
    return FileResponse(carta.pdf_emitido.open("rb"), content_type="application/pdf", as_attachment=True, filename=f"carta-{carta.numerador}.pdf")


@roles(E)
@xframe_options_sameorigin
def carta_previa(request, pk):
    carta = get_object_or_404(Carta.objects.select_related("pedido", "version__mapa", "lote"), pk=pk)
    if carta.estado == "BORRADOR":
        archivo = pdf_carta(carta)
    elif carta.pdf_emitido:
        archivo = carta.pdf_emitido.open("rb")
    else:
        from django.http import Http404
        raise Http404("Esta carta no tiene un PDF original almacenado.")
    return FileResponse(archivo, content_type="application/pdf", as_attachment=False, filename=f"carta-{carta.numerador}.pdf")


@roles(A)
def usuarios(request):
    return render(request, "usuarios.html", {"usuarios": Usuario.objects.order_by("username")})


@roles(A)
def usuario_editar(request, pk=None):
    usuario = get_object_or_404(Usuario, pk=pk) if pk else None
    anterior = {"usuario": usuario.username, "nombre": usuario.nombre_completo, "rol": usuario.rol, "activo": usuario.is_active} if usuario else None
    form = UsuarioForm(request.POST or None, instance=usuario)
    if request.method == "POST" and form.is_valid():
        if usuario and usuario.pk == request.user.pk and (not form.cleaned_data["is_active"] or form.cleaned_data["rol"] != A):
            form.add_error(None, "No puede desactivar su propia cuenta ni cambiar su rol.")
        else:
            with transaction.atomic():
                usuario = form.save()
                registrar(request, "EDITAR_USUARIO" if anterior else "CREAR_USUARIO", "usuario", usuario.pk,
                          anterior=anterior, nuevo={"usuario": usuario.username, "nombre": usuario.nombre_completo, "rol": usuario.rol, "activo": usuario.is_active, "contrasena_cambiada": bool(form.cleaned_data["contrasena"])})
            messages.success(request, "Usuario guardado.")
            return redirect("usuarios")
    return render(request, "formulario.html", {"titulo": "Usuario", "form": form})


@roles(P, C, A)
def auditoria(request):
    eventos = Auditoria.objects.select_related("usuario").order_by("-fecha")
    usuario = request.GET.get("usuario", "").strip()
    accion = request.GET.get("accion", "").strip()
    fecha = request.GET.get("fecha", "").strip()
    if usuario:
        eventos = eventos.filter(usuario__username__icontains=usuario)
    if accion:
        eventos = eventos.filter(accion__icontains=accion)
    if fecha:
        try:
            from datetime import date
            eventos = eventos.filter(fecha__date=date.fromisoformat(fecha))
        except ValueError:
            messages.error(request, "Fecha de filtro no válida.")
    return render(request, "auditoria.html", {"pagina": Paginator(eventos, 50).get_page(request.GET.get("pagina"))})
