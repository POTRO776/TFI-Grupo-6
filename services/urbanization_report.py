"""Self-contained HTML reports for urbanization analyses."""
import base64
from html import escape
from pathlib import Path
from typing import Any, Dict, Iterable, Optional, Sequence


def _value(value: Any) -> str:
    if value is None or value == "":
        return "No disponible"
    if isinstance(value, float):
        return f"{value:,.2f}"
    return str(value)


def _table(headers: Sequence[str], rows: Iterable[Sequence[Any]]) -> str:
    header_html = "".join(f"<th>{escape(str(header))}</th>" for header in headers)
    rows_html = []
    for row in rows:
        cells = "".join(f"<td>{escape(_value(value))}</td>" for value in row)
        rows_html.append(f"<tr>{cells}</tr>")
    if not rows_html:
        rows_html.append(f'<tr><td colspan="{len(headers)}">Sin datos disponibles.</td></tr>')
    return (
        f"<table><thead><tr>{header_html}</tr></thead>"
        f"<tbody>{''.join(rows_html)}</tbody></table>"
    )


def _embedded_png_section(label: str, image_path: Optional[str]) -> str:
    if not image_path or not Path(image_path).is_file():
        return ""
    image_bytes = Path(image_path).read_bytes()
    if len(image_bytes) > 8 * 1024 * 1024:
        return f"<p>{escape(label)}: imagen omitida por superar 8 MB.</p>"
    encoded = base64.b64encode(image_bytes).decode("ascii")
    return (
        f"<figure><figcaption>{escape(label)}</figcaption>"
        f'<img alt="{escape(label)}" src="data:image/png;base64,{encoded}"></figure>'
    )


def build_urbanization_report_html(
    result: Dict[str, Any],
    bbox: Sequence[float],
    geometry: Optional[Dict[str, Any]] = None,
    osm_features: Optional[Dict[str, Any]] = None,
    temporal_change: Optional[Dict[str, Any]] = None,
    source_comparison: Optional[Dict[str, Any]] = None,
    map_overlays: Optional[Dict[str, Optional[str]]] = None,
) -> str:
    """Build a portable HTML report, escaping all values originating in data."""
    analysis = result["analisis_urbanizacion"]
    source = result.get("modelo", result.get("coleccion_stac", "No disponible"))
    year = result.get("año_referencia", "No disponible")
    geometry_type = geometry.get("type", "BBox") if geometry else "BBox"
    bbox_text = ", ".join(f"{float(value):.6f}" for value in bbox)
    report_rows = [
        ("Fuente", source),
        ("Año", year),
        ("Geometría", geometry_type),
        ("BBox [min lon, min lat, max lon, max lat]", bbox_text),
        ("CRS del ráster", result.get("crs_raster")),
        ("Superficie analizada (ha)", analysis.get("superficie_analizada_ha")),
        ("Área por celda (m²)", (
            f"{result.get('area_celda_min_m2')}–{result.get('area_celda_max_m2')}"
            if result.get("area_celda_min_m2") != result.get("area_celda_max_m2")
            else result.get("area_celda_min_m2")
        )),
    ]

    sections = [
        "<h2>Datos del análisis</h2>" + _table(["Dato", "Valor"], report_rows),
        "<h2>Resumen urbano</h2>" + _table(
            ["Métrica", "Valor"],
            [
                ("Superficie construida (ha)", analysis.get("construida_ha")),
                ("Porcentaje construido", analysis.get("porcentaje_construido")),
                ("Superficie no construida (ha)", analysis.get("no_construida_ha")),
                ("Porcentaje no construido", analysis.get("porcentaje_no_construido")),
                ("Celdas clasificadas como construidas", analysis.get("celdas_construidas")),
                ("Manchas conectadas", analysis.get("manchas_conectadas")),
                ("Mancha mayor (ha)", analysis.get("mancha_mayor_ha")),
            ],
        ),
    ]

    if source_comparison:
        sections.append(
            "<h2>Acuerdo urbano ESA / Esri</h2>"
            + _table(
                ["Categoría", "Superficie (ha)", "Área común (%)"],
                [
                    ("Construido en ambas", source_comparison.get("ambas_construido_ha"),
                     source_comparison.get("ambas_construido_pct")),
                    ("Construido solo en ESA", source_comparison.get("solo_esa_ha"),
                     source_comparison.get("solo_esa_pct")),
                    ("Construido solo en Esri", source_comparison.get("solo_esri_ha"),
                     source_comparison.get("solo_esri_pct")),
                    ("Área válida común", source_comparison.get("superficie_comun_ha"), ""),
                ],
            )
        )

    if osm_features is not None:
        road_rows = [
            (label, count, osm_features.get("road_length_by_type", {}).get(label, 0))
            for label, count in sorted(osm_features.get("road_types", {}).items())
        ]
        surface_rows = [
            (label, count, osm_features.get("road_length_by_surface", {}).get(label, 0))
            for label, count in sorted(osm_features.get("surface_types", {}).items())
        ]
        sections.append(
            "<h2>OpenStreetMap</h2>"
            + _table(
                ["Dato", "Valor"],
                [
                    ("Edificios mapeados", osm_features.get("building_count", 0)),
                    ("Tramos viales mapeados", osm_features.get("road_count", 0)),
                    ("Longitud vial aproximada (km)", osm_features.get("road_length_km", 0)),
                    ("Fecha base OSM", osm_features.get("osm_timestamp")),
                    ("Atribución", osm_features.get("attribution")),
                ],
            )
            + "<h3>Vías por tipo</h3>"
            + _table(["Tipo de vía", "Tramos", "Longitud aproximada (km)"], road_rows)
            + "<h3>Vías por superficie etiquetada</h3>"
            + _table(["Superficie OSM", "Tramos", "Longitud aproximada (km)"], surface_rows)
            + "<p>La longitud se calcula geodésicamente sobre la geometría recortada al área seleccionada. "
            "La superficie se reporta solo según la etiqueta explícita de OSM; si falta, queda como "
            "“Superficie no especificada”. La cobertura OSM puede ser incompleta y no es catastro.</p>"
        )
    else:
        sections.append(
            "<h2>OpenStreetMap</h2><p>No se cargaron datos OSM para esta selección.</p>"
        )

    if temporal_change:
        sections.append(
            "<h2>Cambio temporal Esri</h2>"
            + _table(
                ["Métrica", "Valor"],
                [
                    ("Período", f"{temporal_change.get('año_inicial')}–{temporal_change.get('año_final')}"),
                    ("Crecimiento neto (ha)", temporal_change.get("crecimiento_neto_ha")),
                    ("Nueva urbanización (ha)", temporal_change.get("nueva_urbanizacion_ha")),
                    ("Urbanización perdida (ha)", temporal_change.get("urbanizacion_perdida_ha")),
                    ("Superficie común (ha)", temporal_change.get("superficie_comun_ha")),
                ],
            )
            + "<p>El cambio representa una transición de clase detectada, no confirma por sí sola "
            "una obra o demolición en terreno.</p>"
        )

    sections.append(
        "<h2>Limitaciones e interpretación</h2>"
        "<ul><li>La clase de cobertura construida no equivale a huellas individuales de edificios.</li>"
        "<li>La comparación entre fuentes describe desacuerdo, no determina cuál es más precisa.</li>"
        "<li>Los datos de OpenStreetMap dependen del mapeo colaborativo y pueden estar incompletos.</li>"
        "<li>Las longitudes viales son aproximadas y corresponden a los tramos OSM dentro de la geometría.</li></ul>"
    )
    if map_overlays:
        map_sections = [
            _embedded_png_section(label, path)
            for label, path in map_overlays.items()
        ]
        map_sections = [section for section in map_sections if section]
        if map_sections:
            sections.insert(2, "<h2>Mapas temáticos</h2>" + "".join(map_sections))
    style = """
    :root{color-scheme:light}body{font-family:Arial,sans-serif;max-width:1000px;margin:2rem auto;
    padding:0 1rem;color:#203040}h1{color:#176b52}h2{margin-top:2rem;color:#245a78}
    table{width:100%;border-collapse:collapse;margin:1rem 0}th,td{border:1px solid #ccd6dd;
    padding:.55rem;text-align:left}th{background:#eaf1f5}tr:nth-child(even){background:#f7f9fa}
    img{max-width:100%;height:auto;border:1px solid #ccd6dd}figure{margin:1rem 0}
    footer{margin-top:2rem;color:#52616b;font-size:.9rem}
    """
    return (
        "<!doctype html><html lang=\"es\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        "<title>Informe de análisis urbano</title>"
        f"<style>{style}</style></head><body>"
        "<h1>Informe de análisis urbano</h1>"
        f"<p>Generado por TFI Grupo 6 · Año {escape(_value(year))}</p>"
        f"{''.join(sections)}"
        "<footer>OpenStreetMap contributors — Open Database License (ODbL), cuando corresponda.</footer>"
        "</body></html>"
    )
