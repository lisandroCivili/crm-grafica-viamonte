import uuid
from datetime import datetime, timezone
from sqlalchemy import Column, String, Integer, Date, DateTime, Time, ForeignKey, JSON, Text, Boolean, UniqueConstraint
from sqlalchemy.orm import relationship
from database import Base
from money import Money, Cantidad

# Estados por los que puede pasar un Trabajo. Única fuente de verdad: el router
# valida contra esta lista y el frontend arma el Kanban con estos mismos nombres.
ESTADOS_TRABAJO = ["Aprobado", "En Diseño", "En Producción", "Entregado", "Cancelado"]

# Cuántos días sigue viéndose en el Kanban un trabajo ya entregado. Pasado ese
# plazo sale del tablero (no se borra: queda en la ficha del cliente). Sin este
# corte la columna "Entregado" acumularía para siempre todo lo que la gráfica
# entregó desde el día uno. Única fuente de verdad: el filtro del listado y el
# texto de la columna salen de acá.
DIAS_ENTREGADO_EN_TABLERO = 15

# Estados por los que puede pasar un Cheque. Mismo criterio que ESTADOS_TRABAJO:
# única fuente de verdad, validada desde el schema para que un estado inventado
# no llegue nunca a la base. Las transiciones válidas entre ellos las define
# routers/cheques.py; esto sólo acota el universo de valores posibles.
ESTADOS_CHEQUE = ["En Cartera", "Depositado", "Cobrado", "Endosado", "Rechazado"]

# Estado con el que nace un cheque. Los demás se alcanzan por transición.
ESTADO_CHEQUE_INICIAL = "En Cartera"

# Qué hizo el usuario, para la tabla de auditoría. Verbos en pasado porque cada
# fila se lee como una frase: "marcos editó Trabajo OP-000012".
ACCION_ALTA = "creó"
ACCION_EDICION = "editó"
ACCION_BAJA = "eliminó"
ACCION_INGRESO = "ingresó"
ACCION_INGRESO_FALLIDO = "intento fallido"


def ahora_local():
    """Hora local del taller para los registros que se agrupan por día.

    El dashboard agrupa por fecha local: un pago cargado a las 22:00 fechado en
    UTC caía al día siguiente y, cerca de fin de mes, en el período equivocado.
    Consistente con gastos y cheques, que ya usan date.today().

    Ojo: HistorialStock e HistorialCheque siguen guardando UTC con timezone
    (son cronológicos, no contables). Mezclar unos con otros en Python lanza
    TypeError: unificarlos es una migración aparte.
    """
    return datetime.now()

class Cliente(Base):
    __tablename__ = "clientes"
    id = Column(String, primary_key=True, index=True, default=lambda: str(uuid.uuid4()))
    nombre_completo = Column(String, nullable=False)
    nombre_empresa = Column(String, nullable=True)
    razon_social = Column(String, nullable=True)
    domicilio = Column(String, nullable=True)
    localidad = Column(String, nullable=True)
    condicion_iva = Column(String, nullable=True)
    dni_cuit = Column(String, index=True, nullable=False)
    telefono = Column(String, nullable=False)
    frecuencia_recompra_dias = Column(Integer, nullable=True)

    trabajos = relationship("Trabajo", back_populates="cliente")
    pagos = relationship("Movimiento", back_populates="cliente")

class Trabajo(Base):
    __tablename__ = "trabajos"
    id = Column(String, primary_key=True, index=True, default=lambda: str(uuid.uuid4()))
    cliente_id = Column(String, ForeignKey("clientes.id"), nullable=False)
    descripcion_producto = Column(String, nullable=False)
    cantidad = Column(Integer, nullable=False)
    estado = Column(String, default="Aprobado")
    fecha_creacion = Column(Date, nullable=False)
    fecha_comienzo = Column(Date, nullable=True)
    fecha_entrega = Column(Date, nullable=True)
    precio_venta = Column(Money, nullable=False)
    costo_total_materiales = Column(Money, nullable=False)
    forma_pago_heredada = Column(String, nullable=True)
    notas_iniciales = Column(Text, nullable=True) # <-- Nota opcional al crear

    # --- Datos de la boleta física (orden de producción) ---
    # La "descripción" de la boleta es descripcion_producto, definido arriba.
    medida_terminado = Column(String, nullable=True)
    medida_pliego = Column(String, nullable=True)
    corte_pliego = Column(String, nullable=True)
    tintas = Column(String, nullable=True)
    troquelado = Column(String, nullable=True)
    barniz = Column(String, nullable=True)
    otros = Column(Text, nullable=True)

    # El papel se guarda dos veces a propósito y no es duplicación:
    # - papel_tipo es lo que se lee en la boleta (texto libre).
    # - papel_id es opcional y sólo existe para saber QUÉ descontar del stock.
    # Si el papel lo trae el cliente o se compra en el momento, hay texto sin FK
    # y al imprimir la orden no se descuenta nada.
    papel_tipo = Column(String, nullable=True)
    papel_id = Column(String, ForeignKey("stock.id"), nullable=True)
    cantidad_pliegos = Column(Cantidad, nullable=True) # consumo de papel (cantidad = unidades terminadas)

    # --- Emisión de la orden ---
    # orden_impresa es el guard de idempotencia: el stock se descuenta una sola
    # vez, cuando pasa de False a True. Reimprimir sólo regenera el PDF.
    orden_impresa = Column(Boolean, default=False)
    numero_orden = Column(String, index=True, nullable=True) # se asigna recién al imprimir
    fecha_orden_impresa = Column(DateTime, nullable=True)

    # Espejo de orden_impresa para el camino inverso: al cancelar un trabajo se
    # ofrece devolver los pliegos al stock, y este flag garantiza que el
    # reingreso pase una sola vez aunque se cancele y reactive varias veces.
    papel_devuelto = Column(Boolean, default=False)

    # --- Emisión del remito (orden de entrega) ---
    # LEGACY / CONGELADO: asumía un solo remito por trabajo. Reemplazado por la
    # relación entregas (ver clase Entrega más abajo), que admite varias
    # entregas parciales, cada una con su propio remito. Ya no los escribe
    # ningún endpoint ni los expone TrabajoResponse; se conservan sin tocar
    # porque trabajos tiene FKs entrantes (movimientos, notas, cheques, gastos,
    # items_presupuesto) y recrear la tabla es un riesgo innecesario. Los datos
    # que ya tenían quedaron migrados a Entrega (ver migraciones/).
    remito_impreso = Column(Boolean, default=False)
    numero_remito = Column(String, index=True, nullable=True)
    fecha_remito_impreso = Column(DateTime, nullable=True)

    # --- Visibilidad en el Kanban ---
    # El tablero muestra los entregados de los últimos DIAS_ENTREGADO_EN_TABLERO días: sin
    # eso, a los pocos meses la columna "Entregado" acumula todo lo que pasó por
    # la gráfica y deja de servir para trabajar. Este flag es la salida manual
    # para el que ya se entregó y no se quiere seguir viendo (se archiva antes de
    # que venza la ventana). No borra ni cambia nada del trabajo: sólo lo saca
    # del tablero. Sigue entero en la ficha de su cliente.
    archivado = Column(Boolean, default=False)

    cliente = relationship("Cliente", back_populates="trabajos")
    notas = relationship("Nota", back_populates="trabajo")
    papel = relationship("ArticuloStock")
    # Cada fila es UN renglón de UN remito que incluyó a este trabajo (ver
    # ItemEntrega). Un remito puede combinar varios trabajos del mismo
    # cliente, así que esto NO es "los remitos de este trabajo": es "en qué
    # remitos, y con qué cantidad, apareció este trabajo".
    entregas = relationship(
        "ItemEntrega", back_populates="trabajo",
        order_by="ItemEntrega.id",
    )
    archivos = relationship(
        "ArchivoTrabajo", back_populates="trabajo",
        cascade="all, delete-orphan", order_by="ArchivoTrabajo.fecha_subida",
    )

class Entrega(Base):
    """Un remito: el papel que firma el cliente al retirar mercadería.

    Es la cabecera (cliente, número, fecha); el detalle (qué trabajos y
    cuánto de cada uno) vive en ItemEntrega, mismo patrón que
    Presupuesto/ItemPresupuesto. Existe como cabecera separada porque un
    remito puede combinar VARIOS trabajos del mismo cliente en una sola
    entrega física (ej: el cliente retira parte de dos pedidos distintos en
    la misma visita) — antes de esto, un remito era siempre de un solo
    trabajo, pero esa hipótesis no se sostuvo.

    numero_remito es unique porque no hay guard de "primera vez": cada
    remito es una acción de negocio real y repetible, así que siempre se
    asigna un número nuevo al crearlo (ver _generar_numero_remito en
    routers/entregas.py). La unicidad es lo que evita que dos clics
    simultáneos peguen el mismo número; el endpoint reintenta si choca.
    """
    __tablename__ = "entregas"
    id = Column(String, primary_key=True, index=True, default=lambda: str(uuid.uuid4()))
    cliente_id = Column(String, ForeignKey("clientes.id"), nullable=False, index=True)
    numero_remito = Column(String, unique=True, index=True, nullable=False)
    fecha = Column(DateTime, nullable=False)
    condicion_venta = Column(String, nullable=True)
    transporte = Column(String, nullable=True)
    cantidad_bultos = Column(Integer, nullable=True)
    referencia = Column(Text, nullable=True)
    destinatario = Column(JSON, nullable=True)

    cliente = relationship("Cliente")
    items = relationship(
        "ItemEntrega", back_populates="entrega",
        cascade="all, delete-orphan", order_by="ItemEntrega.id",
    )


class ItemEntrega(Base):
    """Un renglón de un remito: cuánto de UN trabajo se entregó en ESE remito.

    numero_remito y fecha no se duplican acá: son propiedades que leen la
    cabecera (self.entrega), así que TrabajoResponse.entregas (que expone
    filas de esta clase) sigue mostrando esos datos como si fueran propios,
    sin que el frontend tenga que saber que ahora viven en otro lado.
    """
    __tablename__ = "items_entrega"
    id = Column(String, primary_key=True, index=True, default=lambda: str(uuid.uuid4()))
    entrega_id = Column(String, ForeignKey("entregas.id"), nullable=False, index=True)
    trabajo_id = Column(String, ForeignKey("trabajos.id"), nullable=False, index=True)
    cantidad = Column(Integer, nullable=False)
    descripcion_emitida = Column(Text, nullable=True)

    entrega = relationship("Entrega", back_populates="items")
    trabajo = relationship("Trabajo", back_populates="entregas")

    @property
    def numero_remito(self) -> str:
        return self.entrega.numero_remito

    @property
    def fecha(self):
        return self.entrega.fecha


class ArchivoTrabajo(Base):
    """Un archivo (imagen o PDF) adjunto a un Trabajo. Sólo el metadata vive
    acá — el archivo en sí se guarda en disco bajo DIR_DATOS/uploads/trabajos
    (ver archivos.py), nunca en la base.

    nombre_archivo es el nombre generado (uuid4 + extensión) con el que vive
    en disco: nunca se usa el nombre que trae el navegador para el path
    (riesgo de path traversal / colisión). nombre_original se guarda aparte
    sólo para mostrarlo y como nombre de descarga.
    """
    __tablename__ = "archivos_trabajo"
    id = Column(String, primary_key=True, index=True, default=lambda: str(uuid.uuid4()))
    trabajo_id = Column(String, ForeignKey("trabajos.id"), nullable=False, index=True)
    nombre_archivo = Column(String, nullable=False)
    nombre_original = Column(String, nullable=False)
    content_type = Column(String, nullable=False)
    tamano_bytes = Column(Integer, nullable=False)
    fecha_subida = Column(DateTime, default=ahora_local)

    trabajo = relationship("Trabajo", back_populates="archivos")

class Movimiento(Base):
    __tablename__ = "movimientos"
    id = Column(String, primary_key=True, index=True, default=lambda: str(uuid.uuid4()))
    cliente_id = Column(String, ForeignKey("clientes.id"), nullable=False)
    trabajo_id = Column(String, ForeignKey("trabajos.id"), nullable=True)
    fecha = Column(DateTime, default=ahora_local)
    monto = Column(Money, nullable=False)
    tipo = Column(String, nullable=False) # 'Pago', 'Edición', 'Ajuste'
    metodo = Column(String, nullable=True) # Ej: 'Efectivo', 'Transferencia'
    descripcion = Column(String, nullable=False) # Ej: "Pago parcial factura X" o "Edición de cantidad"

    cliente = relationship("Cliente", back_populates="pagos")

class Nota(Base):
    __tablename__ = "notas"
    id = Column(String, primary_key=True, index=True, default=lambda: str(uuid.uuid4()))
    cliente_id = Column(String, ForeignKey("clientes.id"), nullable=False)
    trabajo_id = Column(String, ForeignKey("trabajos.id"), nullable=True)
    texto = Column(Text, nullable=False)
    fecha_creacion = Column(DateTime, default=ahora_local)

    trabajo = relationship("Trabajo", back_populates="notas")

class Presupuesto(Base):
    """Cabecera de un presupuesto. El detalle (uno o varios productos) vive en
    ItemPresupuesto: un presupuesto real de la gráfica lleva varios trabajos en
    el mismo comprobante (ej: bolsas + cajas + papel antigrasa).

    Los datos de cada producto (descripción, cantidad, precio, papel, costos)
    se movieron al ítem. Acá quedan sólo los datos de cabecera comunes a todo el
    presupuesto: cliente, número, estado, fecha y el historial de versiones.
    """
    __tablename__ = "presupuestos"
    id = Column(String, primary_key=True, index=True, default=lambda: str(uuid.uuid4()))
    # Opcional: un presupuesto se puede guardar como borrador sin cliente asignado
    # todavía. Se le carga el cliente más adelante, antes de convertirlo a trabajo.
    cliente_id = Column(String, ForeignKey("clientes.id"), nullable=True)
    version_de = Column(String, ForeignKey("presupuestos.id"), nullable=True) # Para el historial de duplicados
    numero_secuencia = Column(String, index=True, nullable=True) # Ej: "0001-000015" (número de comprobante)
    # Estado de cabecera. Con varios ítems convertidos a varios trabajos es
    # informativo ("mejor esfuerzo"): la verdad productiva vive en cada Trabajo.
    estado = Column(String, default="Borrador")
    convertido_a_trabajo = Column(Boolean, default=False)
    fecha_creacion = Column(Date, nullable=False)
    observaciones = Column(Text, nullable=True)
    iva_precio = Column(String, nullable=True)
    validez_dias = Column(Integer, nullable=True)
    condicion_pago = Column(String, nullable=True)
    plazo_entrega = Column(String, nullable=True)
    lugar_entrega = Column(String, nullable=True)

    cliente = relationship("Cliente")
    # cascade delete-orphan: borrar el presupuesto (sólo si no está convertido y
    # no tiene versiones) borra sus ítems; reemplazar la lista en un PUT limpia
    # los huérfanos. Un ítem de un presupuesto no convertido es un borrador, no
    # un movimiento histórico.
    items = relationship(
        "ItemPresupuesto",
        back_populates="presupuesto",
        cascade="all, delete-orphan",
        order_by="ItemPresupuesto.orden",
    )


class ItemPresupuesto(Base):
    """Un producto dentro de un presupuesto. Al convertir el presupuesto, cada
    ítem se vuelve un Trabajo propio (uno se produce por separado del otro).

    El precio que ve el cliente es precio_unitario, que tipea el usuario; el
    total del ítem es cantidad * precio_unitario y el del presupuesto la suma de
    sus ítems. Los costos internos (detalles_costos) y el margen son opcionales:
    sólo alimentan la hoja de costos interna y el cálculo de ganancia, no el
    precio de venta.
    """
    __tablename__ = "items_presupuesto"
    id = Column(String, primary_key=True, index=True, default=lambda: str(uuid.uuid4()))
    presupuesto_id = Column(String, ForeignKey("presupuestos.id"), nullable=False)
    orden = Column(Integer, nullable=False, default=0)  # posición en el comprobante

    # Lo que ve el cliente:
    descripcion = Column(String, nullable=False)
    cantidad = Column(Integer, nullable=False)
    precio_unitario = Column(Money, nullable=False)

    # Costos internos OPCIONALES (hoja de costos y ganancia). costo_materiales se
    # deriva de detalles_costos; el margen queda a título informativo.
    detalles_costos = Column(JSON, nullable=True)
    costo_materiales = Column(Money, nullable=True)
    margen_ganancia = Column(Money, nullable=True)

    # El papel se guarda dos veces, mismo criterio que en Trabajo:
    # - material/gramaje son texto libre y es lo que se lee en el presupuesto.
    # - papel_id es opcional y sólo existe para saber QUÉ descontar del stock.
    # El trabajo que nace de este ítem lo hereda al convertirse; sin esto la
    # orden de producción nunca descontaría papel.
    material = Column(String, nullable=True)
    gramaje = Column(String, nullable=True)
    papel_id = Column(String, ForeignKey("stock.id"), nullable=True)
    cantidad_pliegos = Column(Cantidad, nullable=True)

    # Trabajo generado al convertir ESTE ítem (1 ítem -> 1 trabajo). Reemplaza al
    # viejo Presupuesto.trabajo_id: el vínculo presupuesto<->trabajo es por ítem.
    trabajo_id = Column(String, ForeignKey("trabajos.id"), nullable=True)

    presupuesto = relationship("Presupuesto", back_populates="items")
    papel = relationship("ArticuloStock")

class Gasto(Base):
    __tablename__ = "gastos"
    id = Column(String, primary_key=True, index=True, default=lambda: str(uuid.uuid4()))
    trabajo_id = Column(String, ForeignKey("trabajos.id"), nullable=True) # <-- ESTO ES LO NUEVO
    categoria = Column(String, nullable=False)
    concepto = Column(String, nullable=False)
    monto = Column(Money, nullable=False)
    fecha = Column(Date, nullable=False)
    metodo_pago = Column(String, default="Efectivo")     # <-- NUEVO
    comprobante = Column(String, default="Sin comprobante") # <-- NUEVO
    # Quién autorizó/hizo el gasto. 'General' es el gasto del taller sin dueño puntual.
    responsable = Column(String, default="General")

class ArticuloStock(Base):
    __tablename__ = "stock"
    id = Column(String, primary_key=True, index=True, default=lambda: str(uuid.uuid4()))
    nombre = Column(String, nullable=False)
    categoria = Column(String, default="General")
    proveedor = Column(String, nullable=True)
    cantidad = Column(Cantidad, default=0)
    unidad = Column(String, default="unidades")
    stock_minimo = Column(Cantidad, default=5)
    costo_unitario = Column(Money, default=0)
    ultima_actualizacion = Column(Date, nullable=False)
    # Dimensiones del papel (sólo papeles comprados por peso): permiten
    # recalcular pliegos en recompras sin volver a tipear los datos.
    largo_cm = Column(Cantidad, nullable=True)
    ancho_cm = Column(Cantidad, nullable=True)
    gramaje_grs = Column(Cantidad, nullable=True)

class HistorialStock(Base):
    __tablename__ = "historial_stock"
    id = Column(String, primary_key=True, index=True, default=lambda: str(uuid.uuid4()))
    articulo_id = Column(String, ForeignKey("stock.id"), nullable=False)
    diferencia = Column(Cantidad, nullable=False) # Guardaremos +50 o -200
    motivo = Column(String, nullable=False)
    fecha = Column(DateTime, default=lambda: datetime.now(timezone.utc)) # Para saber hasta la hora

class Cheque(Base):
    __tablename__ = "cheques"
    id = Column(String, primary_key=True, index=True, default=lambda: str(uuid.uuid4()))
    cliente_id = Column(String, ForeignKey("clientes.id"), nullable=True)
    # Recibido: cheque de un cliente (entra plata al cobrarse).
    # Emitido: cheque propio para pagarle a un proveedor (sale plata).
    clasificacion = Column(String, default="Recibido")
    # Opcional: trabajo al que se imputa el cobro de un cheque Recibido. Permite
    # calcular la ganancia proporcional cuando el cheque se marca 'Cobrado'.
    trabajo_id = Column(String, ForeignKey("trabajos.id"), nullable=True)
    banco = Column(String, nullable=False)
    numero = Column(String, nullable=False)
    monto = Column(Money, nullable=False)
    fecha_emision = Column(Date, nullable=False)
    fecha_cobro = Column(Date, nullable=False)
    estado = Column(String, default="En Cartera") # En Cartera, Depositado, Cobrado, Endosado, Rechazado
    destinatario_endoso = Column(String, nullable=True)
    # Fecha en la que el cheque se endosó. Endosar equivale a cobrar (el dinero
    # realiza la ganancia del trabajo) y a la vez pagar: por eso los cálculos la
    # usan igual que fecha_cobro. Se completa al pasar el cheque a 'Endosado'.
    fecha_endoso = Column(Date, nullable=True)

class HistorialCheque(Base):
    __tablename__ = "historial_cheques"
    id = Column(String, primary_key=True, index=True, default=lambda: str(uuid.uuid4()))
    cheque_id = Column(String, ForeignKey("cheques.id"), nullable=False)
    estado_anterior = Column(String, nullable=True)
    estado_nuevo = Column(String, nullable=True)
    detalle = Column(String, nullable=False) # Ej: "monto 5000 -> 6000" o el motivo de una reversión
    fecha = Column(DateTime, default=lambda: datetime.now(timezone.utc))

class Empleado(Base):
    """Persona que trabaja en el taller y a la que se le carga asistencia.

    No se borra nunca si ya tiene asistencia cargada: se da de baja con
    activo=False. Un empleado inactivo desaparece de la planilla del día, pero
    sus horas históricas siguen existiendo y siguen sumando en los resúmenes de
    períodos anteriores. Es el mismo criterio de trazabilidad que protege a
    Movimiento y al historial de stock: el dato pasado no se toca.
    """
    __tablename__ = "empleados"
    id = Column(String, primary_key=True, index=True, default=lambda: str(uuid.uuid4()))
    nombre = Column(String, nullable=False)
    activo = Column(Boolean, default=True)

    registros = relationship("RegistroAsistencia", back_populates="empleado")

class RegistroAsistencia(Base):
    """Un día de trabajo de un empleado: a qué hora entró y a qué hora salió.

    Un solo tramo por día y por empleado. La jornada partida (se fue al mediodía
    y volvió) se anota en observaciones, no se parte en dos filas.

    Las horas son nullable a propósito: la planilla tiene que poder guardar una
    fila con sólo observaciones ('franco', 'faltó') o con la entrada cargada
    mientras el empleado todavía no salió.

    Las horas trabajadas NO se guardan: se derivan de entrada y salida en
    calculos.horas_trabajadas, igual que el total de un presupuesto se deriva de
    sus ítems. Persistirlas abriría la puerta a que queden desfasadas si se
    corrige un horario.
    """
    __tablename__ = "registros_asistencia"
    id = Column(String, primary_key=True, index=True, default=lambda: str(uuid.uuid4()))
    empleado_id = Column(String, ForeignKey("empleados.id"), nullable=False)
    fecha = Column(Date, nullable=False, index=True)
    hora_entrada = Column(Time, nullable=True)
    hora_salida = Column(Time, nullable=True)
    observaciones = Column(Text, nullable=True)

    empleado = relationship("Empleado", back_populates="registros")

    # Un empleado no puede tener dos registros el mismo día. El router igual
    # hace upsert, así que en la práctica esto no se dispara: está para que una
    # planilla enviada dos veces no pueda duplicar filas ni por error.
    __table_args__ = (
        UniqueConstraint("empleado_id", "fecha", name="uq_asistencia_empleado_fecha"),
    )

class Usuario(Base):
    """Quién entra al sistema y con qué alcance.

    El rol es un PUESTO (ver ROLES en seguridad.py), no una persona: el día que
    cambie el personal se da de baja el usuario y se crea otro con el mismo rol,
    sin tocar una línea de código. El nombre sí es la persona, para que la
    auditoría pueda decir quién hizo cada cosa.

    No se borra nunca: se da de baja con activo=False, mismo criterio que
    Empleado. Un usuario borrado dejaría sin autor lo que haya hecho.

    Separado de Empleado a propósito: Empleado es a quien se le carga asistencia
    (puede no tener acceso al sistema) y Usuario es quien se loguea (puede no
    fichar). Quien sea las dos cosas se vincula por empleado_id.
    """
    __tablename__ = "usuarios"
    id = Column(String, primary_key=True, index=True, default=lambda: str(uuid.uuid4()))
    # El nombre con el que se loguea. Se guarda siempre en minúsculas (lo
    # normalizan el router y el script de alta) para que 'Marcos' y 'marcos'
    # sean el mismo usuario y el unique no se pueda esquivar cambiando mayúsculas.
    nombre = Column(String, nullable=False, unique=True, index=True)
    password_hash = Column(String, nullable=False)
    rol = Column(String, nullable=False)
    activo = Column(Boolean, default=True)
    fecha_creacion = Column(DateTime, default=ahora_local)
    ultimo_login = Column(DateTime, nullable=True)

    empleado_id = Column(String, ForeignKey("empleados.id"), nullable=True)
    empleado = relationship("Empleado")

class Auditoria(Base):
    """Quién cambió qué y cuándo. Una fila por cada cosa que se tocó en la base.

    Existe porque el sistema pasó de un .exe que usaba una sola persona a tres
    personas entrando desde tres computadoras: si un trabajo aparece cancelado o
    un gasto con otro monto, tiene que poder saberse quién lo hizo sin preguntar.

    Es SÓLO LECTURA desde la API (routers/auditoria.py no tiene POST, PUT ni
    DELETE): un registro que se puede editar no registra nada.

    No reemplaza a HistorialStock ni a HistorialCheque, que son historiales de
    dominio (uno alimenta el costo del papel, el otro la máquina de estados del
    cheque). Éste es transversal y responde otra pregunta.

    Tres decisiones que no se leen solas:

    - entidad_id NO es ForeignKey. Apunta a tablas distintas y, sobre todo, a
      filas que ya no existen: el asiento de un borrado es el más valioso del
      log. Con el PRAGMA de foreign_keys activo (database.py) una FK haría
      fallar el DELETE o se llevaría puesto el rastro.
    - usuario_nombre duplica el nombre a propósito. Es el hecho histórico ("lo
      hizo marcos"), no un puntero; mismo criterio que papel_tipo vs papel_id en
      Trabajo. Además deja el log legible sin join, y es lo único que queda
      cuando el autor es un intento de ingreso fallido (usuario_id en null).
    - fecha usa ahora_local y no UTC como HistorialStock/HistorialCheque: se
      filtra por rango de fechas del taller, así que un cambio de las 22:00 tiene
      que caer en el día de hoy (ver ahora_local() arriba).
    """
    __tablename__ = "auditoria"
    id = Column(String, primary_key=True, index=True, default=lambda: str(uuid.uuid4()))
    fecha = Column(DateTime, default=ahora_local, index=True)

    # En null sólo para el intento de ingreso fallido: ahí no hay usuario que
    # apuntar, pero el intento igual tiene que quedar asentado.
    usuario_id = Column(String, ForeignKey("usuarios.id"), nullable=True)
    usuario_nombre = Column(String, nullable=False)

    accion = Column(String, nullable=False)   # ACCION_ALTA, ACCION_EDICION...
    entidad = Column(String, nullable=False, index=True)  # "Trabajo", "Cliente"...
    entidad_id = Column(String, nullable=True, index=True)

    # Cómo se lee la fila en la pantalla: "Trabajo OP-000012 (Juan Pérez)".
    resumen = Column(String, nullable=False)
    # Qué cambió exactamente: "estado: Aprobado -> En Diseño". Lo arma
    # auditoria.cambios(). En null cuando la acción no tiene diff (un alta).
    detalle = Column(Text, nullable=True)

    usuario = relationship("Usuario")
