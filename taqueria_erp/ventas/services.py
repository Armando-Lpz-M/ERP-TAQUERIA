"""Reglas de negocio de las órdenes: productos, avance en cocina, cobro y descuento de inventario."""
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from rest_framework.exceptions import PermissionDenied, ValidationError

from cocina.models import Ingrediente
from empleados.audit import registrar_evento
from inventario.models import SalidaInventario

from .models import ItemOrden, Orden, Ticket

ESTADOS_EDITABLES = {"abierta", "en_proceso", "lista"}
ITEMS_PENDIENTES = ("nuevo", "en_preparacion")
CENTAVO = Decimal("0.01")


def orden_que_ocupa(mesa, excluir=None):
    """La orden sin cobrar ni cancelar que ocupa la mesa, o None si está libre."""
    ordenes = Orden.objects.filter(mesa=mesa, estado__in=ESTADOS_EDITABLES)
    if excluir is not None:
        ordenes = ordenes.exclude(pk=excluir.pk)
    return ordenes.order_by("creada").first()


def validar_mesa_libre(mesa, excluir=None):
    """Una mesa no acepta otra orden hasta que la anterior se cobre o se cancele."""
    if mesa is None:
        return
    ocupante = orden_que_ocupa(mesa, excluir)
    if ocupante is not None:
        raise ValidationError({"mesa": f"La mesa {mesa.numero} ya tiene la orden #{ocupante.pk} sin cobrar."})


def recalcular_estado(orden):
    """
    El estado de una orden activa sale de sus productos: en_proceso si cocina está preparando algo,
    abierta si hay productos nuevos sin tomar (o ninguno), lista si todo está listo.
    """
    if orden.estado not in ESTADOS_EDITABLES:
        return orden
    estados = set(orden.items.values_list("estado", flat=True))
    if "en_preparacion" in estados:
        orden.estado = "en_proceso"
    elif "nuevo" in estados or not estados:
        orden.estado = "abierta"
    else:
        orden.estado = "lista"
    orden.save(update_fields=["estado", "actualizada"])
    return orden


def validar_orden_editable(orden):
    if orden.estado not in ESTADOS_EDITABLES:
        raise ValidationError("La orden ya está cerrada.")


def validar_item_modificable(item, rol):
    """El mesero solo cambia o quita lo que cocina aún no ha tomado; caja y el dueño, cualquier producto."""
    if rol == "mesero" and item.estado != "nuevo":
        raise PermissionDenied("Cocina ya tomó este producto; solo caja o el dueño pueden cambiarlo.")


@transaction.atomic
def agregar_item(orden, rol, producto, cantidad, notas=""):
    """Agrega una ronda más a la cuenta de la mesa, en cualquier momento antes de cobrar."""
    orden = Orden.objects.select_for_update().get(pk=orden.pk)
    validar_orden_editable(orden)
    notas = (notas or "").strip()

    # Solo se junta con un renglón igual que cocina todavía no haya tomado
    existente = orden.items.filter(producto=producto, notas=notas, estado="nuevo").first()
    if existente:
        existente.cantidad += cantidad
        existente.save(update_fields=["cantidad"])
    else:
        ItemOrden.objects.create(
            orden=orden, producto=producto, cantidad=cantidad, notas=notas, precio_unitario=producto.precio
        )
    return recalcular_estado(orden)


@transaction.atomic
def modificar_item(orden, rol, item_id, datos):
    orden = Orden.objects.select_for_update().get(pk=orden.pk)
    validar_orden_editable(orden)
    item = orden.items.filter(pk=item_id).first()
    if item is None:
        raise ValidationError({"item": "El producto no pertenece a esta orden."})
    validar_item_modificable(item, rol)

    campos = []
    if "cantidad" in datos:
        item.cantidad = datos["cantidad"]
        campos.append("cantidad")
    if "notas" in datos:
        item.notas = datos["notas"].strip()
        campos.append("notas")
    if campos:
        item.save(update_fields=campos)
        recalcular_estado(orden)
    return orden


@transaction.atomic
def quitar_item(orden, rol, item_id):
    orden = Orden.objects.select_for_update().get(pk=orden.pk)
    validar_orden_editable(orden)
    item = orden.items.filter(pk=item_id).first()
    if item is None:
        raise ValidationError({"item": "El producto no pertenece a esta orden."})
    validar_item_modificable(item, rol)
    item.delete()
    return recalcular_estado(orden)


@transaction.atomic
def avanzar_cocina(orden, es_admin, destino):
    """
    Acciones de cocina sobre los productos pendientes de una orden:
      en_proceso: toma los productos nuevos (el dueño también puede regresar a preparación los ya listos)
      lista:      marca listos los que están en preparación (o los nuevos, si cocina se saltó "preparando")
      abierta:    solo el dueño; regresa todos los productos a nuevos
    Devuelve el estado anterior y el nuevo de la orden.
    """
    orden = Orden.objects.select_for_update().get(pk=orden.pk)
    validar_orden_editable(orden)
    items = orden.items
    anterior = orden.estado

    if destino == "en_proceso":
        if items.filter(estado="nuevo").exists():
            items.filter(estado="nuevo").update(estado="en_preparacion")
        elif es_admin and items.filter(estado="listo").exists():
            items.filter(estado="listo").update(estado="en_preparacion")
        else:
            raise ValidationError({"estado": "No hay productos nuevos que preparar."})
    elif destino == "lista":
        pendientes = items.filter(estado="en_preparacion")
        if not pendientes.exists():
            pendientes = items.filter(estado="nuevo")
        if not pendientes.exists():
            raise ValidationError({"estado": "No hay productos pendientes en esta orden."})
        pendientes.update(estado="listo")
    elif destino == "abierta":
        if not es_admin:
            raise PermissionDenied("Cocina solo puede tomar productos nuevos y marcarlos listos.")
        items.update(estado="nuevo")
    else:
        raise ValidationError({"estado": "Estado no válido para el flujo de cocina."})

    recalcular_estado(orden)
    return anterior, orden.estado


def _descontar_ingredientes(orden, items):
    """Registra una salida de inventario (motivo venta) por cada ingrediente de las recetas."""
    consumo = defaultdict(Decimal)
    for item in items:
        for receta in item.producto.receta.all():
            consumo[receta.ingrediente_id] += receta.cantidad * item.cantidad

    for ingrediente_id in sorted(consumo):
        cantidad = consumo[ingrediente_id].quantize(CENTAVO, rounding=ROUND_HALF_UP)
        if cantidad <= 0:
            continue
        # Bloquea la fila para que dos cobros simultáneos no se pisen el stock
        ingrediente = Ingrediente.objects.select_for_update().get(pk=ingrediente_id)
        SalidaInventario.objects.create(
            ingrediente=ingrediente,
            cantidad=cantidad,
            motivo="venta",
            notas=f"Orden #{orden.pk}",
        )


@transaction.atomic
def cobrar_orden(orden, usuario, metodo_pago, pagado_con=None, request=None):
    orden = Orden.objects.select_for_update().get(pk=orden.pk)
    if orden.estado in {"pagada", "cancelada"}:
        raise ValidationError("La orden ya está cerrada.")

    items = list(orden.items.select_related("producto").prefetch_related("producto__receta"))
    if not items:
        raise ValidationError("La orden no tiene productos.")

    total = sum((item.subtotal for item in items), Decimal("0"))
    if metodo_pago == "efectivo":
        pagado_con = total if pagado_con is None else pagado_con
        if pagado_con < total:
            raise ValidationError({"pagado_con": "El pago es menor al total."})
    else:
        pagado_con = None

    estado_anterior = orden.estado
    orden.estado = "pagada"
    orden.save(update_fields=["estado", "actualizada"])
    orden.items.update(estado="listo")  # cobrado = servido; nada queda pendiente en cocina
    ticket = Ticket.objects.create(orden=orden, total=total, metodo_pago=metodo_pago, pagado_con=pagado_con)
    _descontar_ingredientes(orden, items)

    registrar_evento(
        usuario=usuario,
        accion="cobro_orden",
        objeto=orden,
        nuevo=total,
        detalle={"ticket_id": ticket.pk, "metodo_pago": metodo_pago, "estado_anterior": estado_anterior},
        request=request,
    )
    return ticket
