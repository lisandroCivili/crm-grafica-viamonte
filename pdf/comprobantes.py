"""Elementos de diseño compartidos por el presupuesto y el remito."""
from io import BytesIO
import re
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table

from pdf.comun import ruta_asset

ANCHO, ALTO = A4
MARGEN = 30
ANCHO_UTIL = ANCHO - 2 * MARGEN
BORDE = colors.HexColor("#8B273C")
FONDO_TABLA = colors.HexColor("#F8F2F3")
ESTILO = ParagraphStyle("comprobante", fontName="Helvetica", fontSize=10, leading=14)
ESTILO_CHICO = ParagraphStyle("comprobante-chico", parent=ESTILO, fontSize=9, leading=12)
ESTILO_CENTRADO = ParagraphStyle("comprobante-centrado", parent=ESTILO_CHICO, alignment=1)
ESTILO_NUMERO = ParagraphStyle("comprobante-numero", parent=ESTILO_CHICO, alignment=2)


def datos_destinatario(cliente):
    if cliente is None:
        return {}
    cuit = (cliente.dni_cuit or "").strip()
    digitos = re.sub(r"[-\s]", "", cuit)
    nombres = (cliente.razon_social, cliente.nombre_empresa, cliente.nombre_completo)
    return {
        "nombre": next((n.strip() for n in nombres if n and n.strip()), ""),
        "domicilio": cliente.domicilio,
        "localidad": cliente.localidad,
        "condicion_iva": cliente.condicion_iva,
        "cuit": f"{digitos[:2]}-{digitos[2:10]}-{digitos[10:]}" if re.fullmatch(r"[0-9]{11}", digitos) else None,
    }


def parrafo(valor, estilo=ESTILO, etiqueta=None):
    contenido = escape(str(valor if valor is not None else "").strip()).replace("\n", "<br/>")
    if etiqueta:
        contenido = f"<b>{escape(etiqueta)}</b> {contenido}"
    return Paragraph(contenido, estilo)


def recuadro(contenido, anchos=None):
    return Table(contenido, colWidths=anchos or [ANCHO_UTIL], hAlign="CENTER", style=[
        ("BOX", (0, 0), (-1, -1), 0.9, BORDE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 9),
        ("RIGHTPADDING", (0, 0), (-1, -1), 9),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ])


def bloque_destinatario(datos):
    mitad = ANCHO_UTIL / 2
    return [
        recuadro([[parrafo(datos.get("nombre"), etiqueta="Señores:")]]),
        Spacer(1, 3),
        recuadro([[parrafo(datos.get("domicilio"), etiqueta="Domicilio:"),
                   parrafo(datos.get("localidad"), etiqueta="Localidad:")]],
                 [ANCHO_UTIL * 0.56, ANCHO_UTIL * 0.44]),
        Spacer(1, 3),
        recuadro([[parrafo(datos.get("condicion_iva"), etiqueta="I.V.A.:"),
                   parrafo(datos.get("cuit"), etiqueta="CUIT:")]], [mitad, mitad]),
    ]


def tabla_detalle(titulos, filas, anchos, altura_minima):
    cabecera = [parrafo("", ESTILO_CENTRADO, etiqueta=titulo) for titulo in titulos]
    estilo = [
        ("BOX", (0, 0), (-1, -1), 0.9, BORDE),
        ("LINEBELOW", (0, 0), (-1, 0), 0.7, BORDE),
        ("BACKGROUND", (0, 0), (-1, 0), FONDO_TABLA),
        ("LINEBEFORE", (1, 0), (-1, -1), 0.45, BORDE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]
    datos = [cabecera, *filas]
    tabla = Table(datos, colWidths=anchos, repeatRows=1, splitInRow=1, style=estilo)
    _, altura = tabla.wrap(ANCHO_UTIL, ALTO)
    if altura < altura_minima:
        tabla = Table(
            [*datos, [""] * len(titulos)], colWidths=anchos,
            minRowHeights=[0] * len(datos) + [altura_minima - altura],
            repeatRows=1, splitInRow=1, style=estilo,
        )
    return tabla


def generar_comprobante(titulo, numero, fecha, leyenda, contenido, *, clase=None, marca_agua=None):
    buffer = BytesIO()
    documento = SimpleDocTemplate(
        buffer, pagesize=A4, title=f"{titulo.title()} {numero}",
        leftMargin=MARGEN - 6, rightMargin=MARGEN - 6, topMargin=161, bottomMargin=37,
    )
    logo = ruta_asset("logo-comprobantes.png")
    imagen_fondo = ruta_asset(marca_agua) if marca_agua else None

    def dibujar_pagina(c, doc):
        if imagen_fondo:
            c.saveState()
            c.setFillAlpha(0.55)
            c.drawImage(imagen_fondo, 147, 243, width=342, height=119, preserveAspectRatio=True)
            c.restoreState()

        c.setStrokeColor(BORDE)
        c.setLineWidth(1.15)
        c.roundRect(18, 22, ANCHO - 36, ALTO - 44, 9)
        if logo:
            c.drawImage(logo, MARGEN + 8, ALTO - 99, width=164, height=71,
                        preserveAspectRatio=True, anchor="sw", mask="auto")
        else:
            c.setFont("Helvetica-Bold", 15)
            c.drawString(MARGEN + 8, ALTO - 69, "GRÁFICA VIAMONTE")

        c.setFillColor(colors.black)
        c.setFont("Helvetica-Bold", 8.5)
        c.drawString(MARGEN + 8, ALTO - 111, "Daniel Enrique Soria")
        c.setFont("Helvetica", 8.5)
        c.drawString(MARGEN + 8, ALTO - 123, "Parque Logístico Manantiales, Galpón 48 · Tel. 434-2890")
        c.drawString(MARGEN + 8, ALTO - 135, "igv.srl@hotmail.com · San Miguel de Tucumán")
        c.drawString(MARGEN + 8, ALTO - 147, "IVA Responsable Inscripto · CUIT 20-08285232-9")

        derecha = ANCHO - MARGEN - 7
        if clase:
            c.roundRect(274, ALTO - 64, 27, 27, 4)
            c.setFont("Helvetica-Bold", 15)
            c.drawCentredString(287.5, ALTO - 56, clase)
        c.setFont("Helvetica-Bold", 23)
        c.drawRightString(derecha, ALTO - 59, titulo)
        c.setFont("Helvetica", 11)
        c.drawRightString(derecha, ALTO - 78, f"N.º {numero}")
        c.setFont("Helvetica", 8)
        c.drawRightString(derecha, ALTO - 93, leyenda)

        c.roundRect(325, ALTO - 146, derecha - 325, 35, 5)
        c.setFont("Helvetica-Bold", 8)
        c.drawString(332, ALTO - 124, "FECHA")
        c.setFont("Helvetica", 10)
        c.drawRightString(derecha - 8, ALTO - 138, f"S. M. de Tucumán, {fecha}")

        c.setFont("Helvetica", 8)
        c.drawString(MARGEN, 28, "Gráfica Viamonte")
        c.drawRightString(ANCHO - MARGEN, 28, str(doc.page))

    documento.build(contenido, onFirstPage=dibujar_pagina, onLaterPages=dibujar_pagina)
    return buffer.getvalue()
