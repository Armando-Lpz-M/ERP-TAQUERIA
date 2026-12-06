"""
Carga datos de prueba realistas para desarrollo local: empleados con acceso, menú con recetas,
inventario con movimientos, turnos y dos semanas de ventas (más órdenes abiertas para hoy).

Solo corre contra SQLite; en cualquier otra base (Supabase/PostgreSQL) se niega salvo con --forzar.

    python manage.py cargar_datos_prueba              # primera vez
    python manage.py cargar_datos_prueba --reiniciar  # borra ventas, movimientos y turnos y vuelve a generarlos
"""
import random
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone

from cocina.models import Categoria, Ingrediente, Producto, RecetaIngrediente
from empleados.models import Empleado, EventoAuditoria, Turno
from empleados.permissions import sincronizar_grupos_rol
from inventario.models import EntradaInventario, Proveedor, SalidaInventario
from ventas import services
from ventas.models import ItemOrden, Mesa, Orden, Ticket

PASSWORD = 'Taqueria-2026'
DIAS_DE_HISTORIAL = 14

EMPLEADOS = [
    # username, nombre, apellido, rol, teléfono
    ('dueno', 'Armando', 'López', 'admin', '55 1234 5678'),
    ('cajero', 'Lucía', 'Hernández', 'cajero', '55 2345 6789'),
    ('mesero1', 'Carlos', 'Ramírez', 'mesero', '55 3456 7890'),
    ('mesero2', 'Fernanda', 'Torres', 'mesero', '55 4567 8901'),
    ('taquero', 'Don Chucho', 'Martínez', 'taquero', '55 5678 9012'),
]

PROVEEDORES = [
    ('Tortillería La Esperanza', 'Doña Mary', '55 1111 2222', 'pedidos@laesperanza.mx'),
    ('Carnes Don Chuy', 'Jesús Ortega', '55 3333 4444', 'ventas@carnesdonchuy.mx'),
    ('Abarrotes El Sol', 'Paty Sánchez', '55 5555 6666', ''),
    ('Refresquera del Centro', 'Ruta 14', '55 7777 8888', ''),
]

# nombre, unidad, stock mínimo, cantidad de la compra inicial, costo unitario, proveedor
INGREDIENTES = [
    ('Tortilla', 'pza', 100, 600, '0.80', 'Tortillería La Esperanza'),
    ('Carne al pastor', 'kg', 3, 15, '145.00', 'Carnes Don Chuy'),
    ('Suadero', 'kg', 2, 8, '160.00', 'Carnes Don Chuy'),
    ('Bistec', 'kg', 2, 6, '180.00', 'Carnes Don Chuy'),
    ('Chorizo', 'kg', 1.5, 1, '120.00', 'Carnes Don Chuy'),  # queda en stock bajo
    ('Queso Oaxaca', 'kg', 1, 4, '130.00', 'Abarrotes El Sol'),
    ('Piña', 'pza', 2, 6, '35.00', 'Abarrotes El Sol'),
    ('Cebolla', 'kg', 1, 5, '28.00', 'Abarrotes El Sol'),
    ('Cilantro', 'kg', 0.5, 1.5, '40.00', 'Abarrotes El Sol'),
    ('Limón', 'kg', 1, 4, '32.00', 'Abarrotes El Sol'),
    ('Aguacate', 'kg', 1, 0.8, '95.00', 'Abarrotes El Sol'),  # queda en stock bajo
    ('Pan telera', 'pza', 10, 40, '4.50', 'Tortillería La Esperanza'),
    ('Horchata', 'l', 3, 12, '18.00', 'Abarrotes El Sol'),
    ('Jamaica', 'l', 3, 12, '15.00', 'Abarrotes El Sol'),
    ('Refresco 600 ml', 'pza', 12, 48, '14.00', 'Refresquera del Centro'),
    ('Cerveza', 'pza', 12, 36, '22.00', 'Refresquera del Centro'),
]

# categoría -> [(producto, precio, descripción, receta {ingrediente: cantidad})]
MENU = {
    'Tacos': [
        ('Taco al pastor', '18.00', 'Con piña, cebolla y cilantro', {'Tortilla': 1, 'Carne al pastor': 0.06, 'Piña': 0.05, 'Cebolla': 0.01, 'Cilantro': 0.005}),
        ('Taco de suadero', '20.00', '', {'Tortilla': 1, 'Suadero': 0.07, 'Cebolla': 0.01, 'Cilantro': 0.005}),
        ('Taco de bistec', '22.00', '', {'Tortilla': 1, 'Bistec': 0.07, 'Cebolla': 0.01, 'Cilantro': 0.005}),
        ('Taco campechano', '22.00', 'Bistec con chorizo', {'Tortilla': 1, 'Bistec': 0.04, 'Chorizo': 0.03, 'Cebolla': 0.01}),
        ('Taco de chorizo', '18.00', '', {'Tortilla': 1, 'Chorizo': 0.06, 'Cebolla': 0.01, 'Cilantro': 0.005}),
    ],
    'Especialidades': [
        ('Gringa de pastor', '45.00', 'Tortilla de harina con queso', {'Tortilla': 2, 'Carne al pastor': 0.1, 'Queso Oaxaca': 0.05, 'Piña': 0.05}),
        ('Volcán', '35.00', 'Tortilla dorada con queso', {'Tortilla': 1, 'Suadero': 0.06, 'Queso Oaxaca': 0.05}),
        ('Quesadilla', '40.00', '', {'Tortilla': 1, 'Queso Oaxaca': 0.08}),
        ('Torta de pastor', '65.00', '', {'Pan telera': 1, 'Carne al pastor': 0.15, 'Aguacate': 0.05, 'Cebolla': 0.02}),
    ],
    'Bebidas': [
        ('Agua de horchata', '25.00', 'Vaso de 500 ml', {'Horchata': 0.5}),
        ('Agua de jamaica', '25.00', 'Vaso de 500 ml', {'Jamaica': 0.5}),
        ('Refresco', '30.00', '600 ml', {'Refresco 600 ml': 1}),
        ('Cerveza', '40.00', '', {'Cerveza': 1}),
    ],
    'Extras': [
        ('Orden de cebollitas', '25.00', '', {'Cebolla': 0.15}),
        ('Guacamole', '45.00', '', {'Aguacate': 0.2, 'Cebolla': 0.02, 'Cilantro': 0.005, 'Limón': 0.03}),
    ],
}

NOTAS = ['', '', '', '', 'Sin cebolla', 'Sin cilantro', 'Con todo', 'Para llevar', 'Bien dorado', 'Sin salsa']
CLIENTES = ['Juan', 'Ana', 'Pedro', 'Sofía', 'Luis', 'Mariana', 'Para llevar', 'Uber Eats']


class Command(BaseCommand):
    help = 'Carga datos de prueba para desarrollo local (solo SQLite).'

    def add_arguments(self, parser):
        parser.add_argument('--reiniciar', action='store_true', help='Borra ventas, movimientos, turnos y auditoría antes de generar.')
        parser.add_argument('--forzar', action='store_true', help='Permite correr en una base que no es SQLite (¡no en producción!).')

    def handle(self, *args, **options):
        if connection.vendor != 'sqlite' and not options['forzar']:
            raise CommandError(
                f'La base de datos actual es {connection.vendor}, no SQLite. Los datos de prueba son solo para '
                'desarrollo local; revisa DATABASE_URL en .env (o usa --forzar si de verdad quieres cargarlos aquí).'
            )
        if Orden.objects.exists() and not options['reiniciar']:
            raise CommandError('Ya hay órdenes en esta base. Usa --reiniciar para borrar ventas, movimientos y turnos y volver a generarlos.')

        self.azar = random.Random(2026)  # mismos datos cada vez
        self.tz = timezone.get_default_timezone()
        self.hoy = timezone.localdate()

        with transaction.atomic():
            if options['reiniciar']:
                self.reiniciar()
            self.empleados = self.crear_empleados()
            self.crear_mesas()
            self.proveedores = self.crear_proveedores()
            self.ingredientes = self.crear_ingredientes()
            self.productos = self.crear_menu()
            self.crear_movimientos()
            self.crear_turnos()
            self.crear_ventas()

        self.stdout.write(self.style.SUCCESS(
            f'Listo: {Empleado.objects.count()} empleados, {Producto.objects.count()} productos, '
            f'{Ingrediente.objects.count()} ingredientes, {Orden.objects.count()} órdenes, {Ticket.objects.count()} tickets, '
            f'{Turno.objects.count()} turnos.'
        ))
        self.stdout.write(f'Usuarios (contraseña "{PASSWORD}"): ' + ', '.join(f'{u} ({r})' for u, _, _, r, _ in EMPLEADOS))

    # ── Utilidades ──────────────────────────────────────────────

    def fecha(self, dias_atras, hora, minuto=None):
        minuto = self.azar.randint(0, 59) if minuto is None else minuto
        return timezone.make_aware(datetime.combine(self.hoy - timedelta(days=dias_atras), time(hora, minuto)), self.tz)

    def reiniciar(self):
        Orden.objects.all().delete()  # borra items y tickets en cascada
        EntradaInventario.objects.all().delete()
        SalidaInventario.objects.all().delete()
        Turno.objects.all().delete()
        EventoAuditoria.objects.all().delete()
        Ingrediente.objects.update(stock_actual=0)
        self.stdout.write('Ventas, movimientos, turnos y auditoría anteriores borrados.')

    # ── Catálogos ───────────────────────────────────────────────

    def crear_empleados(self):
        empleados = {}
        for username, nombre, apellido, rol, telefono in EMPLEADOS:
            user, _ = User.objects.get_or_create(username=username, defaults={'first_name': nombre, 'last_name': apellido})
            user.set_password(PASSWORD)
            user.is_active = True
            user.save()
            empleado, _ = Empleado.objects.update_or_create(
                usuario=user, defaults={'nombre': nombre, 'apellido': apellido, 'rol': rol, 'telefono': telefono, 'activo': True}
            )
            sincronizar_grupos_rol(empleado)
            empleados[username] = empleado
        # Un empleado dado de baja, para ver el filtro de inactivos
        Empleado.objects.update_or_create(nombre='Roberto', apellido='Díaz', defaults={'rol': 'mesero', 'activo': False})
        return empleados

    def crear_mesas(self):
        for numero in range(1, 9):
            Mesa.objects.update_or_create(numero=numero, defaults={'capacidad': 2 if numero <= 2 else 4 if numero <= 6 else 6, 'activa': True})

    def crear_proveedores(self):
        return {
            nombre: Proveedor.objects.update_or_create(
                nombre=nombre, defaults={'contacto': contacto, 'telefono': telefono, 'email': email, 'activo': True}
            )[0]
            for nombre, contacto, telefono, email in PROVEEDORES
        }

    def crear_ingredientes(self):
        ingredientes = {}
        for nombre, unidad, minimo, _, _, _ in INGREDIENTES:
            ingredientes[nombre], creado = Ingrediente.objects.update_or_create(
                nombre=nombre, defaults={'unidad': unidad, 'stock_minimo': Decimal(str(minimo)), 'activo': True}
            )
            if creado:
                ingredientes[nombre].stock_actual = 0  # el stock entra con las compras
                ingredientes[nombre].save(update_fields=['stock_actual'])
        return ingredientes

    def crear_menu(self):
        productos = {}
        for nombre_categoria, items in MENU.items():
            categoria, _ = Categoria.objects.update_or_create(nombre=nombre_categoria, defaults={'activo': True})
            for nombre, precio, descripcion, receta in items:
                producto, _ = Producto.objects.update_or_create(
                    nombre=nombre, defaults={'categoria': categoria, 'precio': Decimal(precio), 'descripcion': descripcion, 'disponible': True}
                )
                producto.receta.all().delete()
                RecetaIngrediente.objects.bulk_create([
                    RecetaIngrediente(producto=producto, ingrediente=self.ingredientes[ing], cantidad=Decimal(str(cant)))
                    for ing, cant in receta.items()
                ])
                productos[nombre] = producto
        # Un producto agotado, para ver cómo se oculta del menú
        Producto.objects.update_or_create(
            nombre='Taco de lengua', defaults={'categoria': Categoria.objects.get(nombre='Tacos'), 'precio': Decimal('28.00'), 'disponible': False}
        )
        return productos

    # ── Movimientos y turnos ────────────────────────────────────

    def crear_movimientos(self):
        if EntradaInventario.objects.exists():
            return
        for nombre, _, _, cantidad, costo, proveedor in INGREDIENTES:
            # Compra inicial hace dos semanas y una reposición a media semana
            for dias, fraccion in ((DIAS_DE_HISTORIAL, 0.6), (DIAS_DE_HISTORIAL // 2, 0.4)):
                entrada = EntradaInventario.objects.create(
                    ingrediente=self.ingredientes[nombre], proveedor=self.proveedores[proveedor],
                    cantidad=(Decimal(str(cantidad)) * Decimal(str(fraccion))).quantize(Decimal('0.01')),
                    costo_unitario=Decimal(costo), notas='Compra de la semana',
                )
                EntradaInventario.objects.filter(pk=entrada.pk).update(fecha=self.fecha(dias, 9))
        for nombre, cantidad, motivo, notas, dias in (
            ('Tortilla', '12', 'merma', 'Se quemaron en el comal', 5),
            ('Aguacate', '0.30', 'merma', 'Se echaron a perder', 3),
            ('Cebolla', '0.50', 'ajuste', 'Conteo físico', 1),
        ):
            salida = SalidaInventario.objects.create(ingrediente=self.ingredientes[nombre], cantidad=Decimal(cantidad), motivo=motivo, notas=notas)
            SalidaInventario.objects.filter(pk=salida.pk).update(fecha=self.fecha(dias, 21))

    def crear_turnos(self):
        horarios = {'cajero': (11, 20), 'mesero1': (12, 21), 'mesero2': (16, 23), 'taquero': (10, 22)}
        for dias in range(DIAS_DE_HISTORIAL, 0, -1):
            if (self.hoy - timedelta(days=dias)).weekday() == 0:
                continue  # los lunes no abre
            for username, (entra, sale) in horarios.items():
                Turno.objects.create(
                    empleado=self.empleados[username],
                    entrada=self.fecha(dias, entra, self.azar.randint(0, 15)),
                    salida=self.fecha(dias, sale, self.azar.randint(0, 40)),
                )
        # Hoy: turnos abiertos (aún no marcan salida)
        for username in ('cajero', 'mesero1', 'taquero'):
            Turno.objects.create(empleado=self.empleados[username], entrada=self.fecha(0, horarios[username][0], 5))

    # ── Ventas ──────────────────────────────────────────────────

    def crear_orden(self, dias, hora, mesero, estado='pagada', mesa=None, cliente=''):
        orden = Orden.objects.create(mesa=mesa, cliente=cliente, empleado=mesero, estado=estado)
        estado_item = {'abierta': 'nuevo', 'en_proceso': 'en_preparacion'}.get(estado, 'listo')
        for producto in self.azar.sample(list(self.productos.values()), self.azar.randint(1, 4)):
            cantidad = self.azar.randint(1, 4) if producto.precio <= 25 else 1
            ItemOrden.objects.create(orden=orden, producto=producto, cantidad=cantidad, notas=self.azar.choice(NOTAS), estado=estado_item)
        creada = self.fecha(dias, hora)
        Orden.objects.filter(pk=orden.pk).update(creada=creada, actualizada=creada + timedelta(minutes=self.azar.randint(10, 45)))
        return Orden.objects.get(pk=orden.pk)

    def mesa_o_cliente(self):
        if self.azar.random() < 0.7:
            return {'mesa': Mesa.objects.get(numero=self.azar.randint(1, 8))}
        return {'cliente': self.azar.choice(CLIENTES)}

    def crear_ventas(self):
        meseros = [self.empleados['mesero1'], self.empleados['mesero2']]
        horas = [13, 14, 14, 15, 15, 16, 19, 20, 20, 21, 21, 22]  # comida y cena, las horas pico se repiten
        for dias in range(DIAS_DE_HISTORIAL, 0, -1):
            fecha = self.hoy - timedelta(days=dias)
            if fecha.weekday() == 0:
                continue
            cuantas = self.azar.randint(10, 22) if fecha.weekday() >= 4 else self.azar.randint(5, 12)
            for _ in range(cuantas):
                hora = self.azar.choice(horas)
                if self.azar.random() < 0.05:
                    self.crear_orden(dias, hora, self.azar.choice(meseros), estado='cancelada', **self.mesa_o_cliente())
                    continue
                orden = self.crear_orden(dias, hora, self.azar.choice(meseros), **self.mesa_o_cliente())
                self.crear_ticket(orden)

        # Hoy: ventas ya cobradas (con descuento real de inventario) y órdenes en curso
        cajero = self.empleados['cajero'].usuario
        for hora in (13, 13, 14):
            orden = self.crear_orden(0, hora, meseros[0], estado='abierta', **self.mesa_o_cliente())
            services.cobrar_orden(orden, cajero, self.azar.choice(['efectivo', 'tarjeta', 'transferencia']), Decimal('500'))
        self.crear_orden(0, 14, meseros[0], estado='abierta', mesa=Mesa.objects.get(numero=3))
        self.crear_orden(0, 14, meseros[1], estado='abierta', cliente='Para llevar')
        self.crear_orden(0, 14, meseros[0], estado='en_proceso', mesa=Mesa.objects.get(numero=5))
        self.crear_orden(0, 13, meseros[1], estado='lista', mesa=Mesa.objects.get(numero=7))
        # Mesa 1 ya comió y pide otra ronda: lo servido queda listo y lo nuevo vuelve a cocina
        otra_ronda = self.crear_orden(0, 13, meseros[1], estado='lista', mesa=Mesa.objects.get(numero=1))
        ItemOrden.objects.create(orden=otra_ronda, producto=self.productos['Taco al pastor'], cantidad=2, estado='nuevo')
        ItemOrden.objects.create(orden=otra_ronda, producto=self.productos['Agua de horchata'], cantidad=1, estado='nuevo')
        services.recalcular_estado(otra_ronda)

    def crear_ticket(self, orden):
        total = orden.total
        metodo = self.azar.choices(['efectivo', 'tarjeta', 'transferencia'], weights=[60, 30, 10])[0]
        pagado_con = None
        if metodo == 'efectivo':
            billete = Decimal('50') if total <= 50 else Decimal('100') if total <= 100 else Decimal('200') if total <= 200 else Decimal('500')
            pagado_con = max(billete, (total / 50).to_integral_value(rounding='ROUND_CEILING') * 50)
        ticket = Ticket.objects.create(orden=orden, total=total, metodo_pago=metodo, pagado_con=pagado_con)
        Ticket.objects.filter(pk=ticket.pk).update(fecha=orden.actualizada)
