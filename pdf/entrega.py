"""Remito interno con un ejemplar por página A4."""
from datetime import timedelta, timezone

from reportlab.platypus import KeepTogether, PageBreak, Spacer

from pdf.comprobantes import (
    ANCHO_UTIL, ESTILO_CENTRADO, ESTILO_CHICO, ESTILO_NUMERO, bloque_destinatario,
    datos_destinatario, generar_comprobante, parrafo, recuadro, tabla_detalle,
)
from pdf.comun import pesos

HORA_TALLER = timezone(timedelta(hours=-3))


def _contenido_remito(entrega, destinatario, ejemplar):
    contenido = [parrafo(ejemplar, ESTILO_NUMERO), Spacer(1, 3), *bloque_destinatario(destinatario)]
    cantidad_bultos = pesos(entrega.cantidad_bultos) if entrega.cantidad_bultos is not None else None
    filas = [
        [parrafo(pesos(item.cantidad), ESTILO_NUMERO),
         parrafo(item.descripcion_emitida if item.descripcion_emitida is not None else item.trabajo.descripcion_producto)]
        for item in entrega.items
    ]
    contenido.extend([
        Spacer(1, 3),
        recuadro([[parrafo(entrega.condicion_venta, ESTILO_CHICO, "Condición de venta:"),
                   parrafo(entrega.transporte, ESTILO_CHICO, "Transporte:")]],
                 [ANCHO_UTIL * 0.45, ANCHO_UTIL * 0.55]),
        Spacer(1, 5),
        tabla_detalle(("Cantidad", "Descripción"), filas, [78, ANCHO_UTIL - 78], altura_minima=325),
    ])
    if entrega.referencia:
        contenido.extend([Spacer(1, 4), recuadro([[parrafo(entrega.referencia, ESTILO_CHICO, "Referencia:")]])])
    recibido = [
        parrafo("", etiqueta="Recibí conforme"),
        Spacer(1, 18),
        parrafo("Firma __________________ · Aclaración __________________ · DNI __________", ESTILO_CENTRADO),
    ]
    contenido.append(KeepTogether([
        Spacer(1, 5),
        recuadro([[recibido, parrafo(cantidad_bultos, etiqueta="Cantidad de bultos:")]],
                 [ANCHO_UTIL * 0.73, ANCHO_UTIL * 0.27]),
    ]))
    return contenido


def construir_entrega_pdf(entrega, cliente) -> bytes:
    destinatario = entrega.destinatario if entrega.destinatario is not None else datos_destinatario(cliente)
    fecha = "—"
    if entrega.fecha:
        instante = entrega.fecha
        if entrega.destinatario is not None:
            # Las emisiones nuevas se guardan en UTC. Los registros anteriores
            # incluyen fechas de origen diverso y conservan el día ya impreso.
            instante = instante.replace(tzinfo=instante.tzinfo or timezone.utc).astimezone(HORA_TALLER)
        fecha = instante.strftime("%d/%m/%Y")
    contenido = [
        *_contenido_remito(entrega, destinatario, "ORIGINAL"),
        PageBreak(),
        *_contenido_remito(entrega, destinatario, "DUPLICADO"),
    ]
    return generar_comprobante(
        "REMITO", entrega.numero_remito, fecha, "Comprobante interno de entrega",
        contenido, marca_agua="marca-agua-remito.png",
    )
