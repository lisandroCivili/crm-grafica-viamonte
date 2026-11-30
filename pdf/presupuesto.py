"""PDF comercial del presupuesto para el cliente."""
from decimal import Decimal

from reportlab.platypus import Image, KeepTogether, Spacer

from money import Q2
from pdf.comprobantes import (
    ANCHO_UTIL, ESTILO_CENTRADO, ESTILO_CHICO, ESTILO_NUMERO, bloque_destinatario,
    datos_destinatario, generar_comprobante, parrafo, recuadro, tabla_detalle,
)
from pdf.comun import pesos, ruta_asset

_UNIDADES = (
    "cero", "un", "dos", "tres", "cuatro", "cinco", "seis", "siete", "ocho", "nueve",
    "diez", "once", "doce", "trece", "catorce", "quince", "dieciséis", "diecisiete",
    "dieciocho", "diecinueve", "veinte", "veintiún", "veintidós", "veintitrés",
    "veinticuatro", "veinticinco", "veintiséis", "veintisiete", "veintiocho", "veintinueve",
)
_DECENAS = ("", "", "", "treinta", "cuarenta", "cincuenta", "sesenta", "setenta", "ochenta", "noventa")
_CENTENAS = ("", "ciento", "doscientos", "trescientos", "cuatrocientos", "quinientos",
             "seiscientos", "setecientos", "ochocientos", "novecientos")


def _entero_en_letras(numero):
    if numero < 30:
        return _UNIDADES[numero]
    if numero < 100:
        decenas, resto = divmod(numero, 10)
        return _DECENAS[decenas] + (f" y {_UNIDADES[resto]}" if resto else "")
    if numero == 100:
        return "cien"
    if numero < 1000:
        centenas, resto = divmod(numero, 100)
        return _CENTENAS[centenas] + (f" {_entero_en_letras(resto)}" if resto else "")
    for magnitud, singular, plural in (
        (10**24, "cuatrillón", "cuatrillones"), (10**18, "trillón", "trillones"),
        (10**12, "billón", "billones"), (10**6, "millón", "millones"), (1000, "mil", "mil"),
    ):
        if numero >= magnitud:
            cantidad, resto = divmod(numero, magnitud)
            escala = singular if cantidad == 1 else plural
            prefijo = escala if cantidad == 1 and magnitud == 1000 else f"{_entero_en_letras(cantidad)} {escala}"
            return prefijo + (f" {_entero_en_letras(resto)}" if resto else "")


def _total_en_letras(total):
    entero, centavos = divmod(int(abs(Q2(total)) * 100), 100)
    texto = _entero_en_letras(entero)
    if total < 0:
        texto = f"menos {texto}"
    return f"{texto} con {centavos:02d}/100" if centavos else texto


def construir_presupuesto_pdf(presupuesto, cliente) -> bytes:
    totales = [Q2(item.cantidad * item.precio_unitario) for item in presupuesto.items]
    total = Q2(sum(totales, Decimal("0")))
    datos = datos_destinatario(cliente) if cliente else {"nombre": "Sin cliente"}
    contenido = bloque_destinatario(datos)
    filas = [
        [parrafo(pesos(item.cantidad), ESTILO_NUMERO), parrafo(item.descripcion),
         parrafo(f"$ {pesos(item.precio_unitario)}", ESTILO_NUMERO),
         parrafo(f"$ {pesos(importe)}", ESTILO_NUMERO)]
        for item, importe in zip(presupuesto.items, totales)
    ]
    contenido.extend([
        Spacer(1, 6),
        tabla_detalle(("Cant.", "Descripción", "P. unit.", "Importe"), filas,
                      [57, ANCHO_UTIL - 227, 79, 91], altura_minima=306),
    ])
    validez = f"{presupuesto.validez_dias} días" if presupuesto.validez_dias is not None else None
    firma = ruta_asset("firma-facu.png")
    bloque_firma = [parrafo("Gráfica Viamonte", ESTILO_CENTRADO)]
    if firma:
        imagen = Image(firma, width=50, height=34)
        imagen.hAlign = "CENTER"
        bloque_firma.insert(0, imagen)
    contenido.append(KeepTogether([
        Spacer(1, 4),
        recuadro([[parrafo(_total_en_letras(total).upper(), etiqueta="SON PESOS:"),
                   parrafo(f"$ {pesos(total)}", ESTILO_NUMERO, etiqueta="TOTAL")]],
                 [ANCHO_UTIL - 135, 135]),
        Spacer(1, 8),
        recuadro([[parrafo(presupuesto.observaciones, ESTILO_CHICO, "Observaciones:")]]),
        Spacer(1, 4),
        recuadro([
            [parrafo(presupuesto.iva_precio, ESTILO_CHICO, "IVA del precio:"),
             parrafo(validez, ESTILO_CHICO, "Validez de la oferta:"), bloque_firma],
            [parrafo(presupuesto.condicion_pago, ESTILO_CHICO, "Cond. de pago:"),
             parrafo(presupuesto.plazo_entrega, ESTILO_CHICO, "Plazo de entrega:"), ""],
            [parrafo(presupuesto.lugar_entrega, ESTILO_CHICO, "Lugar de entrega:"), "", ""],
        ], [ANCHO_UTIL * 0.41, ANCHO_UTIL * 0.39, ANCHO_UTIL * 0.20]),
    ]))
    numero = presupuesto.numero_secuencia or "s/n"
    if presupuesto.numero_secuencia:
        punto, separador, correlativo = numero.partition("-")
        if separador and correlativo.isdecimal():
            numero = f"{punto} - {correlativo.zfill(8)}"
    fecha = presupuesto.fecha_creacion.strftime("%d/%m/%Y") if presupuesto.fecha_creacion else "—"
    return generar_comprobante("PRESUPUESTO", numero, fecha, "Documento no válido como factura", contenido, clase="X")
