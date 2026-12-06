# Los productos de órdenes que ya estaban en cocina, listas o pagadas heredan el avance de su orden.
from django.db import migrations

ESTADO_ITEM_POR_ORDEN = {"en_proceso": "en_preparacion", "lista": "listo", "pagada": "listo"}


def poblar_estado(apps, schema_editor):
    ItemOrden = apps.get_model("ventas", "ItemOrden")
    for estado_orden, estado_item in ESTADO_ITEM_POR_ORDEN.items():
        ItemOrden.objects.filter(orden__estado=estado_orden).update(estado=estado_item)


class Migration(migrations.Migration):
    dependencies = [("ventas", "0003_itemorden_estado")]
    operations = [migrations.RunPython(poblar_estado, migrations.RunPython.noop)]
