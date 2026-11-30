"""Lo que el sistema tiene que dejar listo cada vez que arranca.

Son dos cosas: que haya con qué entrar, y que el esquema de la base esté al
día. En un servidor la base nace vacía o ya viene con datos reales de antes, y
no hay consola donde correr a mano ni migraciones/migracion_usuarios.py (pide
contraseñas por teclado) ni los scripts de migraciones/ que agregan columnas
(ALTER TABLE). Sin esto, el sistema queda deployado y con la puerta cerrada
para todos, o tirando 500 en cualquier pantalla que toque la columna nueva.
"""
import os

from sqlalchemy import text
from sqlalchemy.orm import Session

import models
from database import SessionLocal
from seguridad import ROL_ADMIN, ROL_ENCARGADO, ROL_MOSTRADOR, hashear_password

# Quién entra al sistema y de qué variable de entorno sale su contraseña la
# primera vez. Son los mismos tres de migracion_usuarios.py: el nombre es la
# persona y el rol es el puesto.
USUARIOS_INICIALES = [
    ("facundo", ROL_ADMIN, "CLAVE_INICIAL_FACUNDO"),
    ("marcos", ROL_ENCARGADO, "CLAVE_INICIAL_MARCOS"),
    ("lucio", ROL_MOSTRADOR, "CLAVE_INICIAL_LUCIO"),
    ("david", ROL_MOSTRADOR, "CLAVE_INICIAL_DAVID"),
    ("ricardo", ROL_MOSTRADOR, "CLAVE_INICIAL_RICARDO"),
    ("antonela", ROL_MOSTRADOR, "CLAVE_INICIAL_ANTONELA"),
    # Sólo se define CLAVE_INICIAL_DEMO en el servicio de demo (repo/deploy
    # aparte, con su propia base): en producción esta variable no existe, así
    # que este usuario nunca nace ahí.
    ("demo", ROL_ADMIN, "CLAVE_INICIAL_DEMO"),
]


def sembrar_usuarios_iniciales() -> list[str]:
    """Da de alta a los usuarios que falten, contra la base del sistema."""
    db = SessionLocal()
    try:
        return _sembrar(db)
    finally:
        db.close()


def _sembrar(db: Session) -> list[str]:
    """Crea los usuarios que falten y tengan contraseña configurada.

    Se saltea a los que ya existen, así que arrancar mil veces da lo mismo que
    arrancar una: no pisa contraseñas ni roles de nadie.

    Las variables de entorno se borran apenas se verifica que los tres pueden
    entrar. Mientras sigan definidas, un usuario dado de baja y borrado a
    propósito volvería a aparecer en el próximo reinicio.

    Devuelve los nombres creados (para el log). NUNCA se loguea una contraseña.
    """
    creados = []
    for nombre, rol, variable in USUARIOS_INICIALES:
        password = os.getenv(variable)
        if not password:
            continue

        ya_existe = db.query(models.Usuario).filter(models.Usuario.nombre == nombre).first()
        if ya_existe:
            continue

        db.add(models.Usuario(
            nombre=nombre,
            password_hash=hashear_password(password),
            rol=rol,
        ))
        db.commit()
        creados.append(nombre)

    return creados


def promover_usuarios_por_entorno() -> None:
    """Promueve a admin a los usuarios listados en PROMOVER_A_ADMIN."""
    db = SessionLocal()
    try:
        _promover_por_entorno(db)
    finally:
        db.close()


def _promover_por_entorno(db: Session) -> None:
    """Promueve a admin a los usuarios listados en PROMOVER_A_ADMIN.

    Formato: "marcos" o "marcos,lucio". Reemplaza al hardcode anterior (que
    forzaba a Marcos a admin en cada arranque sin que se pudiera revertir sin
    tocar el código): la variable se define una vez en Railway y desde ahí la
    promoción queda igual de firme, pero si el día de mañana cambia de puesto,
    alcanza con bajarlo desde la pantalla de usuarios y borrar la variable —
    sin volver a tocar el código ni esperar otro deploy.
    """
    nombres = [n.strip().lower() for n in os.getenv("PROMOVER_A_ADMIN", "").split(",") if n.strip()]
    if not nombres:
        return

    for usuario in db.query(models.Usuario).filter(models.Usuario.nombre.in_(nombres)).all():
        if usuario.rol != ROL_ADMIN:
            usuario.rol = ROL_ADMIN
            print(f"Rol de {usuario.nombre} promovido a admin por PROMOVER_A_ADMIN.")
    db.commit()


def aplicar_migraciones_pendientes() -> None:
    """Suma al esquema las columnas que create_all() no pudo agregar solo, y
    corre los backfills de datos que dependen de tablas nuevas.

    create_all() (main.py) sólo crea tablas que no existen: nunca agrega
    columnas a una tabla ya creada (ver migraciones/README.md). En la compu
    del taller eso se corre a mano, con el backend apagado; en Railway no hay
    consola para eso, así que el propio arranque revisa el esquema real
    contra el que espera el código y aplica lo que falte.
    """
    db = SessionLocal()
    try:
        _migrar_columna_archivado(db)
        _migrar_campos_comprobantes(db)
        _migrar_entregas_legado(db)
    finally:
        db.close()


def _migrar_campos_comprobantes(db: Session) -> None:
    """Agrega los campos opcionales a bases SQLite existentes."""
    columnas_por_tabla = {
        "clientes": {
            "razon_social": "VARCHAR", "domicilio": "VARCHAR",
            "localidad": "VARCHAR", "condicion_iva": "VARCHAR",
        },
        "presupuestos": {
            "observaciones": "TEXT", "iva_precio": "VARCHAR",
            "validez_dias": "INTEGER", "condicion_pago": "VARCHAR",
            "plazo_entrega": "VARCHAR", "lugar_entrega": "VARCHAR",
        },
        "entregas": {
            "condicion_venta": "VARCHAR", "transporte": "VARCHAR",
            "cantidad_bultos": "INTEGER", "referencia": "TEXT", "destinatario": "JSON",
        },
        "items_entrega": {"descripcion_emitida": "TEXT"},
    }
    # SQLite requiere un bloqueo de escritura durante la inspección y los ALTER
    # para que dos procesos de arranque no intenten crear la misma columna.
    db.execute(text("BEGIN IMMEDIATE"))
    for tabla, nuevas in columnas_por_tabla.items():
        existentes = {fila[1] for fila in db.execute(text(f"PRAGMA table_info({tabla})"))}
        for columna, tipo in nuevas.items():
            if columna not in existentes:
                db.execute(text(f"ALTER TABLE {tabla} ADD COLUMN {columna} {tipo}"))
    db.commit()


def _migrar_columna_archivado(db: Session) -> None:
    """Agrega trabajos.archivado si la base todavía no la tiene.

    Mismo cambio que migraciones/migracion_archivo_kanban.py (ahí está el
    detalle de negocio de por qué se archivan los ya entregados); se repite
    acá porque el servidor no tiene consola donde invocar ese script a mano.

    Idempotente: si la columna ya existe, no toca nada.
    """
    columnas = {fila[1] for fila in db.execute(text("PRAGMA table_info(trabajos)"))}
    if "archivado" in columnas:
        return

    db.execute(text("ALTER TABLE trabajos ADD COLUMN archivado BOOLEAN DEFAULT 0"))
    db.execute(text("UPDATE trabajos SET archivado = 0 WHERE archivado IS NULL"))
    db.execute(text(
        "UPDATE trabajos SET archivado = 1 WHERE estado = 'Entregado' AND archivado = 0"
    ))
    db.commit()


def _migrar_entregas_legado(db: Session) -> None:
    """Convierte cada Trabajo.numero_remito legado en un Entrega con un solo
    ItemEntrega, para no perder el historial de remitos ya emitidos.

    Mismo backfill que migraciones/migracion_entregas_parciales.py (ahí está
    el detalle de por qué el remito pasó a admitir varios trabajos); se repite
    acá porque el servidor no tiene consola donde correr ese script a mano.
    No hay ALTER TABLE: 'entregas'/'items_entrega' ya las creó create_all()
    antes de llegar acá (ver el orden de llamadas en main.py).

    Idempotente: sólo migra los trabajos que todavía no tienen ItemEntrega.
    Commitea trabajo por trabajo (no todo junto al final) para que, si uno
    falla, no se pierda lo que ya se migró antes en la misma corrida.
    """
    from datetime import datetime, time

    from sqlalchemy.exc import IntegrityError

    candidatos = db.query(models.Trabajo).filter(models.Trabajo.numero_remito.isnot(None)).all()
    for trabajo in candidatos:
        ya_migrado = db.query(models.ItemEntrega).filter(
            models.ItemEntrega.trabajo_id == trabajo.id
        ).first()
        if ya_migrado:
            continue

        fecha = trabajo.fecha_remito_impreso or datetime.combine(trabajo.fecha_creacion, time.min)
        numero = trabajo.numero_remito
        try:
            entrega = models.Entrega(cliente_id=trabajo.cliente_id, numero_remito=numero, fecha=fecha)
            db.add(entrega)
            db.flush()
        except IntegrityError:
            # El sistema viejo no garantizaba unicidad de numero_remito entre
            # trabajos DISTINTOS (_generar_numero_remito leía el máximo y
            # sumaba 1 sin ningún lock; el guard sólo protegía contra
            # reimprimir el mismo trabajo dos veces). Si dos remitos se
            # imprimieron casi al mismo tiempo históricamente, pueden compartir
            # número. Acá eso NO puede tumbar el arranque entero: se marca el
            # duplicado con un sufijo y sigue.
            db.rollback()
            numero = f"{trabajo.numero_remito}-DUP-{trabajo.id[:8]}"
            entrega = models.Entrega(cliente_id=trabajo.cliente_id, numero_remito=numero, fecha=fecha)
            db.add(entrega)
            db.flush()
            print(f"⚠️  Remito legado duplicado: trabajo {trabajo.id} migrado como {numero}.")

        db.add(models.ItemEntrega(
            entrega_id=entrega.id,
            trabajo_id=trabajo.id,
            cantidad=trabajo.cantidad,
        ))
        db.commit()
