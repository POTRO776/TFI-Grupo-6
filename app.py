"""
Frontend Interactivo con Selección Territorial en Mapa y Asistente ReAct Geoespacial
Soporta:
1. Modelo de IA Deep Learning: ESA WorldCover (10m de resolución - 8+ clases de cobertura)
2. Umbralización Radiométrica: NDVI Sentinel-2 L2A (Bandas B04 y B08 a 10m)
Superposición Georreferenciada Directa sobre el Mapa (ImageOverlay)
Diplomatura Universitaria ISBIA - Lidesia - UNC / Grupo_6_2026
"""
import streamlit as st

st.set_page_config(
    layout="wide",
    page_title="TFI_Grupo_6_2026: Clasificación de Coberturas del suelo con Agentes IA",
    page_icon="🛰️",
    initial_sidebar_state="expanded"
)

import folium
import hashlib
from html import escape as html_escape
from folium.plugins import Draw
from folium.raster_layers import ImageOverlay
from streamlit_folium import st_folium
from rasterio.errors import RasterioError
import json
import os
import math
import pandas as pd
from pathlib import Path
from shapely.geometry import shape

from agent.core import GeoReActAgent
from agent.harness import run_evaluation_harness
from agent.security import get_security_and_sandbox_status
from agent.auth import (
    verify_access_key,
    list_access_keys,
    create_access_key,
    toggle_access_key,
    delete_access_key,
    update_master_or_key_password,
    get_audit_log,
    MAX_FAILED_ATTEMPTS,
)
from tools.base import default_registry
from services.real_satellite_service import (
    search_real_scenes,
    fetch_and_classify_real_scene,
    classify_with_esa_worldcover,
    discover_available_sources,
    estimate_bbox_dimensions,
    DEFAULT_BBOX,
    ESA_WORLDCOVER_CLASSES,
    IO_LULC_CLASSES
)
from services.drainage_service import analyze_drainage_and_slope
from services.landcover_comparison import compare_landcover_classes, summarize_urbanization
from services.urbanization_analysis import (
    compare_urbanization_masks,
    compare_urbanization_sources,
    urbanization_results_csv,
)
from services.openstreetmap_features import OpenStreetMapError, fetch_osm_features
from services.urbanization_report import build_urbanization_report_html
from services.geo_admin_service import (
    get_location_for_bbox, 
    get_administrative_location,
    search_location_argentina
)
from config import OUTPUTS_DIR
import datetime


def _landcover_comparison_context(bbox, geometry, year):
    geometry_key = json.dumps(geometry, sort_keys=True, separators=(",", ":"))
    return tuple(bbox), geometry_key, str(year)


def _clear_landcover_comparison():
    st.session_state.landcover_comparison_results = {}
    st.session_state.landcover_comparison_context = None
    _clear_urbanization_temporal()


def _landcover_selection_context(bbox, geometry):
    return _landcover_comparison_context(bbox, geometry, "urbanization")


def _clear_urbanization_temporal():
    st.session_state.urban_temporal_cache = {"context": None, "results": {}}
    st.session_state.urban_temporal_comparison = None


def _render_landcover_comparison(esa_result, esri_result):
    year = esa_result.get("año_referencia", "N/A")
    st.subheader(f"Comparación ESA WorldCover y Esri | {year}")
    st.caption(
        "Ambos resultados corresponden a la misma selección y año. Las equivalencias entre clases son aproximadas; "
        "los conteos de celdas no se comparan directamente."
    )

    esa_urban = summarize_urbanization(esa_result)
    esri_urban = summarize_urbanization(esri_result)
    with st.expander("🏙️ Resumen de urbanización", expanded=False):
        urban_columns = st.columns(3)
        urban_columns[0].metric(
            "ESA · superficie construida",
            f"{esa_urban['hectareas']:,.1f} ha",
            f"{esa_urban['porcentaje']:.2f}% del área"
        )
        urban_columns[1].metric(
            "Esri · superficie construida",
            f"{esri_urban['hectareas']:,.1f} ha",
            f"{esri_urban['porcentaje']:.2f}% del área"
        )
        urban_columns[2].metric(
            "Diferencia ESA−Esri",
            f"{esa_urban['hectareas'] - esri_urban['hectareas']:+,.1f} ha",
            f"{esa_urban['porcentaje'] - esri_urban['porcentaje']:+.2f} puntos porcentuales",
            delta_color="off"
        )
        st.caption(
            "El resumen toma la clase construida de cada mapa anual; no ejecuta un clasificador urbano independiente."
        )

    source_columns = st.columns(2)
    for column, result, source_name in zip(
        source_columns,
        (esa_result, esri_result),
        ("ESA WorldCover", "Esri / Impact Observatory")
    ):
        with column:
            column.markdown(f"#### {source_name}")
            column.metric("Superficie total", f"{result['superficie_total_ha']:,.1f} ha")
            total_cells = result.get("total_celdas_analizadas", result.get("total_pixeles_10m", 0))
            min_area = result.get("area_celda_min_m2")
            max_area = result.get("area_celda_max_m2")
            if min_area is not None and max_area is not None:
                cell_area = (
                    f"{min_area:,.2f} m²/celda"
                    if min_area == max_area
                    else f"{min_area:,.2f}–{max_area:,.2f} m²/celda"
                )
                column.caption(
                    f"{total_cells:,} celdas | {result.get('crs_raster', 'CRS desconocido')} | {cell_area}"
                )

            class_rows = [
                {
                    "Cobertura": item["nombre"],
                    "Porcentaje": f"{item['porcentaje']}%",
                    "Superficie (ha)": f"{item['hectareas']:,.1f}",
                    "Celdas": f"{item['pixeles']:,}",
                }
                for item in sorted(
                    result["coberturas"].values(),
                    key=lambda item: item["hectareas"],
                    reverse=True
                )
            ]
            st.table(class_rows)

            map_path = result.get("mapa_generado")
            if map_path and os.path.exists(map_path):
                st.image(map_path, caption=f"Clasificación {source_name} {year}", use_container_width=True)

    comparison_rows = [
        {
            "Grupo temático": item["categoria"],
            "ESA (ha)": f"{item['esa_hectareas']:,.1f}",
            "ESA (%)": f"{item['esa_porcentaje']:.2f}%",
            "Esri (ha)": f"{item['esri_hectareas']:,.1f}",
            "Esri (%)": f"{item['esri_porcentaje']:.2f}%",
            "Δ ha (ESA−Esri)": f"{item['diferencia_hectareas']:+,.1f}",
            "Δ puntos porcentuales": f"{item['diferencia_porcentual']:+.2f}",
            "Nota": item["nota"],
        }
        for item in compare_landcover_classes(esa_result, esri_result)
    ]
    st.markdown("#### Comparación por grupos de cobertura")
    st.table(comparison_rows)
    total_difference = esa_result["superficie_total_ha"] - esri_result["superficie_total_ha"]
    st.caption(
        f"Δ de superficie total ESA−Esri: {total_difference:+,.1f} ha. "
        "Un valor positivo en las diferencias por clase indica mayor superficie en ESA."
    )


@st.cache_data(show_spinner=False, ttl=3600)
def cached_admin_location(bbox_tuple: tuple):
    return get_location_for_bbox(list(bbox_tuple))

@st.cache_data(show_spinner=False, ttl=3600)
def cached_sources_catalog(bbox_tuple: tuple, sync_version: int = 0):
    """Descubre y cachea (TTL 1h) las colecciones, años y fechas disponibles en STAC para el BBox."""
    return discover_available_sources(list(bbox_tuple))


@st.cache_data(show_spinner=False)
def cached_urbanization_source_comparison(
    esa_mask_path,
    esri_mask_path,
    output_path,
    esa_file_signature,
    esri_file_signature,
):
    _ = (esa_file_signature, esri_file_signature)
    return compare_urbanization_sources(esa_mask_path, esri_mask_path, output_path)


@st.cache_data(show_spinner=False, ttl=3600)
def cached_osm_features(bbox_tuple, geometry_json):
    selection_geometry = json.loads(geometry_json)
    return fetch_osm_features(bbox_tuple, selection_geometry)


def _create_overlay_base_map(
    overlay_path,
    bounds,
    tile_url,
    attribution,
    tile_name,
    overlay_name,
    opacity,
):
    center = [
        (bounds[0][0] + bounds[1][0]) / 2,
        (bounds[0][1] + bounds[1][1]) / 2,
    ]
    urban_map = folium.Map(
        location=center,
        zoom_start=13,
        tiles=None,
        control_scale=True,
    )
    folium.TileLayer(
        tiles=tile_url,
        attr=attribution,
        name=tile_name,
        overlay=False,
        control=True,
        max_zoom=19,
    ).add_to(urban_map)
    ImageOverlay(
        name=overlay_name,
        image=overlay_path,
        bounds=bounds,
        opacity=opacity,
        interactive=True,
        cross_origin=False,
        zindex=10,
    ).add_to(urban_map)
    urban_map.fit_bounds(bounds, padding=(12, 12))
    folium.LayerControl(position="topright", collapsed=True).add_to(urban_map)
    return urban_map


_OSM_ROAD_COLORS = {
    "motorway": "#d73027",
    "motorway_link": "#f46d43",
    "trunk": "#fdae61",
    "trunk_link": "#fee08b",
    "primary": "#e6ab02",
    "primary_link": "#ffd92f",
    "secondary": "#66bd63",
    "secondary_link": "#a6d96a",
    "tertiary": "#3288bd",
    "tertiary_link": "#74add1",
    "residential": "#756bb1",
    "living_street": "#9e9ac8",
    "unclassified": "#969696",
    "service": "#bdbdbd",
    "track": "#8c510a",
    "road": "#737373",
    "pedestrian": "#1b9e77",
    "footway": "#66a61e",
    "path": "#a6761d",
    "cycleway": "#1f78b4",
    "bridleway": "#a65628",
    "steps": "#666666",
}


def _create_osm_context_map(bounds, buildings, roads):
    center = [
        (bounds[0][0] + bounds[1][0]) / 2,
        (bounds[0][1] + bounds[1][1]) / 2,
    ]
    feature_map = folium.Map(
        location=center,
        zoom_start=13,
        tiles=None,
        control_scale=True,
    )
    folium.TileLayer(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        attr="Tiles &copy; Esri — Source: Esri, Maxar, Earthstar Geographics, and the GIS User Community",
        name="🛰️ Imágenes satelitales Esri",
        overlay=False,
        control=True,
        max_zoom=19,
    ).add_to(feature_map)
    if buildings["features"]:
        folium.GeoJson(
            buildings,
            name="🏘️ Huellas de edificios OSM",
            style_function=lambda _feature: {
                "color": "#b71c1c",
                "weight": 1.2,
                "fillColor": "#ef5350",
                "fillOpacity": 0.45,
            },
            highlight_function=lambda _feature: {"weight": 3, "fillOpacity": 0.75},
            tooltip=folium.GeoJsonTooltip(
                fields=["building", "name", "levels", "height"],
                aliases=["Tipo", "Nombre", "Niveles", "Altura"],
                localize=True,
            ),
        ).add_to(feature_map)

    roads_by_type = {}
    for feature in roads["features"]:
        highway = feature["properties"]["highway"]
        roads_by_type.setdefault(highway, []).append(feature)
    for highway, features in sorted(roads_by_type.items()):
        color = _OSM_ROAD_COLORS.get(highway, "#737373")
        layer = folium.FeatureGroup(
            name=f"🛣️ {features[0]['properties']['road_type']} ({len(features):,})",
            show=False,
        ).add_to(feature_map)
        folium.GeoJson(
            {"type": "FeatureCollection", "features": features},
            style_function=lambda _feature, line_color=color: {
                "color": line_color,
                "weight": 3,
                "opacity": 0.9,
            },
            tooltip=folium.GeoJsonTooltip(
                fields=["road_type", "name", "surface_status", "surface", "length_km"],
                aliases=["Tipo de vía", "Nombre", "Estado de superficie", "Etiqueta surface", "Longitud (km)"],
                localize=True,
            ),
        ).add_to(layer)
    feature_map.fit_bounds(bounds, padding=(12, 12))
    folium.LayerControl(position="topright", collapsed=True).add_to(feature_map)
    return feature_map


def _render_urbanization_analysis(result, bbox, geometry, comparison_results=None):
    if "analisis_urbanizacion" not in result:
        st.info(
            "Este resultado es anterior al análisis urbano completo. Actualizalo con la misma fuente, año y área "
            "para generar las manchas y la cuadrícula."
        )
        if st.button(
            "🔄 Actualizar resultado para Urbanización",
            key=f"refresh_urbanization_{result.get('coleccion_stac')}_{result.get('año_referencia')}"
        ):
            try:
                with st.spinner("Actualizando clasificación y preparando el análisis urbano..."):
                    refreshed = classify_with_esa_worldcover(
                        bbox=bbox,
                        year=str(result.get("año_referencia", "2021")),
                        collection_id=result["coleccion_stac"],
                        selection_geometry=geometry
                    )
                    st.session_state.classification_result = refreshed
                    result_context = _landcover_comparison_context(
                        bbox,
                        geometry,
                        refreshed.get("año_referencia")
                    )
                    if st.session_state.landcover_comparison_context == result_context:
                        st.session_state.landcover_comparison_results[
                            refreshed["coleccion_stac"]
                        ] = refreshed
            except Exception as exc:
                st.error(f"No se pudo actualizar la clasificación: {exc}")
            else:
                st.rerun()
        return

    analysis = result["analisis_urbanizacion"]
    source_name = "Esri / Impact Observatory" if result["coleccion_stac"] == "io-lulc-annual-v02" else "ESA WorldCover"
    year = str(result.get("año_referencia", "N/A"))
    selection_context = _landcover_selection_context(bbox, geometry)

    st.markdown(f"#### 🏙️ Urbanización | {source_name} · {year}")
    st.caption(
        "Separa superficie construida y no construida a partir de la clase anual de cobertura. "
        "No equivale a huellas de edificios ni determina por sí sola el uso legal del suelo."
    )

    metric_columns = st.columns(4)
    metric_columns[0].metric("Superficie construida", f"{analysis['construida_ha']:,.1f} ha")
    metric_columns[1].metric("Porcentaje construido", f"{analysis['porcentaje_construido']:.2f}%")
    metric_columns[2].metric("Superficie no construida", f"{analysis['no_construida_ha']:,.1f} ha")
    metric_columns[3].metric("Porcentaje no construido", f"{analysis['porcentaje_no_construido']:.2f}%")
    st.caption(
        f"Área válida analizada: {analysis['superficie_analizada_ha']:,.2f} ha · "
        f"{analysis['celdas_construidas']:,} celdas construidas · "
        f"clase de origen {result['codigo_clase_construida']}."
    )

    source_comparison = None
    if comparison_results:
        esa_result = comparison_results["esa-worldcover"]
        esri_result = comparison_results["io-lulc-annual-v02"]
        esa_urban = summarize_urbanization(esa_result)
        esri_urban = summarize_urbanization(esri_result)
        esa_non_urban_ha = max(0.0, esa_result["superficie_total_ha"] - esa_urban["hectareas"])
        esri_non_urban_ha = max(0.0, esri_result["superficie_total_ha"] - esri_urban["hectareas"])
        st.subheader("Balance construido y no construido por fuente")
        st.dataframe(
            pd.DataFrame([
                {
                    "Fuente": "ESA WorldCover",
                    "Construido (ha)": esa_urban["hectareas"],
                    "Construido (%)": esa_urban["porcentaje"],
                    "No construido (ha)": round(esa_non_urban_ha, 1),
                    "No construido (%)": round(max(0.0, 100 - esa_urban["porcentaje"]), 2),
                },
                {
                    "Fuente": "Esri / Impact Observatory",
                    "Construido (ha)": esri_urban["hectareas"],
                    "Construido (%)": esri_urban["porcentaje"],
                    "No construido (ha)": round(esri_non_urban_ha, 1),
                    "No construido (%)": round(max(0.0, 100 - esri_urban["porcentaje"]), 2),
                },
            ]),
            use_container_width=True,
            hide_index=True
        )
        comparison_columns = st.columns(2)
        comparison_columns[0].metric(
            "Diferencia construido ESA−Esri",
            f"{esa_urban['hectareas'] - esri_urban['hectareas']:+,.1f} ha",
            f"{esa_urban['porcentaje'] - esri_urban['porcentaje']:+.2f} puntos porcentuales",
            delta_color="off"
        )
        comparison_columns[1].metric(
            "Diferencia no construido ESA−Esri",
            f"{esa_non_urban_ha - esri_non_urban_ha:+,.1f} ha",
            delta_color="off"
        )
        st.caption(
            "Las diferencias describen el desacuerdo entre productos, no cuál fuente es más precisa."
        )
        esa_mask_path = esa_result.get("urban_mask_raster_generado")
        esri_mask_path = esri_result.get("urban_mask_raster_generado")
        if (
            esa_mask_path
            and esri_mask_path
            and os.path.exists(esa_mask_path)
            and os.path.exists(esri_mask_path)
        ):
            esa_file_signature = (
                os.path.getsize(esa_mask_path),
                os.stat(esa_mask_path).st_mtime_ns,
            )
            esri_file_signature = (
                os.path.getsize(esri_mask_path),
                os.stat(esri_mask_path).st_mtime_ns,
            )
            comparison_signature = (
                f"{esa_mask_path}|{esa_file_signature}|{esri_mask_path}|{esri_file_signature}"
            )
            comparison_id = hashlib.sha1(comparison_signature.encode("utf-8")).hexdigest()[:12]
            comparison_path = str(OUTPUTS_DIR / f"urban_disagreement_{comparison_id}.tif")
            try:
                with st.spinner("Alineando las máscaras urbanas para comparar ESA y Esri..."):
                    source_comparison = cached_urbanization_source_comparison(
                        esa_mask_path,
                        esri_mask_path,
                        comparison_path,
                        esa_file_signature,
                        esri_file_signature,
                    )
            except (OSError, RasterioError, ValueError) as exc:
                st.error(f"No se pudo generar el mapa de acuerdo urbano entre fuentes: {exc}")
            else:
                st.subheader("Acuerdo y desacuerdo espacial de urbanización")
                st.caption(
                    "Esri se alinea a la grilla de ESA con vecino más cercano. Las superficies se calculan "
                    "sobre el área válida común; el mapa compara clases, no indica cuál fuente es correcta."
                )
                agreement_columns = st.columns(4)
                agreement_columns[0].metric(
                    "Construido en ambas",
                    f"{source_comparison['ambas_construido_ha']:,.2f} ha",
                    f"{source_comparison['ambas_construido_pct']:.2f}% del área común",
                )
                agreement_columns[1].metric(
                    "Construido solo en ESA",
                    f"{source_comparison['solo_esa_ha']:,.2f} ha",
                    f"{source_comparison['solo_esa_pct']:.2f}% del área común",
                )
                agreement_columns[2].metric(
                    "Construido solo en Esri",
                    f"{source_comparison['solo_esri_ha']:,.2f} ha",
                    f"{source_comparison['solo_esri_pct']:.2f}% del área común",
                )
                agreement_columns[3].metric(
                    "Área válida común",
                    f"{source_comparison['superficie_comun_ha']:,.2f} ha",
                    f"{source_comparison['celdas_comunes']:,} celdas ESA",
                )
                st.caption(
                    "🟩 Coinciden como construido · 🟠 Solo ESA · 🔵 Solo Esri · "
                    "Verde claro: coinciden como no construido · Transparente: sin datos comunes."
                )
                comparison_map = _create_overlay_base_map(
                    source_comparison["overlay_generado"],
                    source_comparison["folium_bounds"],
                    "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
                    "Tiles &copy; Esri — Source: Esri, Maxar, Earthstar Geographics, and the GIS User Community",
                    "🛰️ Imágenes satelitales Esri",
                    "🏙️ Acuerdo urbano ESA / Esri",
                    0.9,
                )
                st_folium(
                    comparison_map,
                    width="100%",
                    height=460,
                    returned_objects=[],
                    key=f"urban_source_comparison_map_{comparison_id}",
                )
        else:
            st.info(
                "El mapa comparativo requiere las máscaras de ambas fuentes. "
                "Volvé a ejecutar ESA y Esri para este año y esta misma área."
            )

    st.checkbox(
        "Resaltar áreas construidas y no construidas en el mapa principal",
        key="show_urbanization_overlay"
    )
    overlay_path = result.get("urban_overlay_generado")
    if overlay_path and os.path.exists(overlay_path):
        bounds = result.get("folium_bounds")
        if bounds and len(bounds) == 2:
            st.subheader("Mapa temático y mapa de calles")
            st.caption(
                "La vista temática original queda a la izquierda y el mapa de calles a la derecha. "
                "Las zonas rojas son píxeles clasificados como construidos, no huellas individuales de viviendas."
            )
            map_id = hashlib.sha1(
                f"{result.get('coleccion_stac')}_{year}_{selection_context}".encode("utf-8")
            ).hexdigest()[:10]
            map_columns = st.columns(2)
            with map_columns[0]:
                st.markdown("##### 🟩 Clasificación urbana")
                st.image(
                    overlay_path,
                    caption="Verde: no construido · Rojo: celdas construidas",
                    use_container_width=True,
                )
            with map_columns[1]:
                st.markdown("##### 🗺️ Mapa de calles")
                urban_map = _create_overlay_base_map(
                    result["urban_overlay_generado"],
                    result["folium_bounds"],
                    "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png",
                    "&copy; OpenStreetMap contributors",
                    "🗺️ Calles OpenStreetMap",
                    "🏘️ Construido (rojo) / no construido (verde)",
                    0.9,
                )
                st_folium(
                    urban_map,
                    width="100%",
                    height=420,
                    returned_objects=[],
                    key=f"urbanization_map_{map_id}_streets",
                )
        else:
            st.image(
                overlay_path,
                caption="Rojo: construido · Verde: no construido · Transparente: fuera del área válida",
                use_container_width=True
            )

    st.subheader("Edificios y red vial de OpenStreetMap")
    st.caption(
        "Las huellas y vías provienen de OpenStreetMap; la cobertura puede ser incompleta y no equivale a "
        "catastro ni a una verificación oficial. La clase vial usa la etiqueta `highway`; la superficie se "
        "marca pavimentada o no pavimentada solo cuando OSM incluye una etiqueta `surface` explícita. "
        "La consulta se limita a áreas de hasta 250 km²."
    )
    osm_context = st.session_state.get("osm_features_context")
    osm_features = (
        st.session_state.get("osm_features_result")
        if osm_context == selection_context
        else None
    )
    osm_button_id = hashlib.sha1(f"{selection_context}|osm-features".encode("utf-8")).hexdigest()[:10]
    if st.button(
        "🗺️ Consultar edificios y caminos en OpenStreetMap",
        key=f"osm_features_{osm_button_id}",
        help="Consulta huellas y vías dentro del área seleccionada; la respuesta se conserva una hora."
    ):
        try:
            with st.spinner("Consultando edificios y caminos en OpenStreetMap..."):
                osm_features = cached_osm_features(
                    tuple(float(coordinate) for coordinate in bbox),
                    selection_context[1],
                )
        except (OpenStreetMapError, ValueError) as exc:
            st.error(f"No se pudieron cargar los datos de OpenStreetMap: {exc}")
        else:
            st.session_state.osm_features_result = osm_features
            st.session_state.osm_features_context = selection_context

    if osm_features is not None:
        osm_columns = st.columns(3)
        osm_columns[0].metric("Huellas mapeadas", f"{osm_features['building_count']:,}")
        osm_columns[1].metric("Tramos viales mapeados", f"{osm_features['road_count']:,}")
        osm_columns[2].metric(
            "Longitud vial aproximada",
            f"{osm_features['road_length_km']:,.2f} km",
            help="Suma geodésica de las vías recortadas a la geometría seleccionada.",
        )
        st.caption(
            f"Fuente: {osm_features['attribution']} · "
            f"Actualización OSM: {osm_features['osm_timestamp'] or 'no informada'}"
        )
        if osm_features["building_count"] or osm_features["road_count"]:
            building_rows = [
                {"Tipo de edificio OSM": kind, "Huellas": count}
                for kind, count in sorted(
                    osm_features["building_types"].items(),
                    key=lambda item: (-item[1], item[0])
                )
            ]
            summary_columns = st.columns(2)
            with summary_columns[0]:
                st.markdown("**Huellas por tipo OSM**")
                if building_rows:
                    st.dataframe(pd.DataFrame(building_rows), use_container_width=True, hide_index=True)
                else:
                    st.info("No se encontraron huellas de edificios mapeadas.")
            with summary_columns[1]:
                st.markdown("**Vías por clase y superficie**")
                road_rows = [
                    {
                        "Categoría": "Tipo de vía",
                        "Clasificación": label,
                        "Tramos": count,
                        "Longitud (km)": osm_features["road_length_by_type"].get(label, 0.0),
                    }
                    for label, count in sorted(osm_features["road_types"].items())
                ] + [
                    {
                        "Categoría": "Superficie",
                        "Clasificación": label,
                        "Tramos": count,
                        "Longitud (km)": osm_features["road_length_by_surface"].get(label, 0.0),
                    }
                    for label, count in sorted(osm_features["surface_types"].items())
                ]
                if road_rows:
                    st.dataframe(
                        pd.DataFrame(road_rows).style.format({"Longitud (km)": "{:,.3f}"}),
                        use_container_width=True,
                        hide_index=True,
                    )
                else:
                    st.info("No se encontraron vías mapeadas.")
            legend_rows = []
            seen_types = set()
            for feature in osm_features["roads"]["features"]:
                properties = feature["properties"]
                highway = properties["highway"]
                if highway in seen_types:
                    continue
                seen_types.add(highway)
                color = _OSM_ROAD_COLORS.get(highway, "#737373")
                legend_rows.append(
                    f'<span style="display:inline-flex;align-items:center;margin:0 .9rem .35rem 0">'
                    f'<span style="display:inline-block;width:18px;height:4px;background:{color};'
                    f'margin-right:6px;border-radius:2px"></span>{html_escape(properties["road_type"])}</span>'
                )
            st.markdown(
                "**Leyenda vial** · Cada tipo se puede activar o desactivar en el control "
                "**Capas** del mapa. Las capas viales comienzan ocultas para evitar saturación."
            )
            if legend_rows:
                st.markdown("".join(legend_rows), unsafe_allow_html=True)
            st.markdown(
                "**Leyenda de superficie OSM** · Pavimentada (etiqueta explícita) · "
                "No pavimentada (etiqueta explícita) · Otra etiqueta de superficie · "
                "Superficie no especificada. El color de las líneas representa el tipo de vía, "
                "no su superficie; este dato aparece en la tabla y al seleccionar una vía."
            )
            st.caption(
                "La longitud se calcula sobre la línea recortada al polígono, con distancia geodésica aproximada. "
                "La superficie es dato explícito de OSM; “sin especificar” no se clasifica como tierra."
            )
            bounds = result.get("folium_bounds")
            if bounds and len(bounds) == 2:
                osm_map = _create_osm_context_map(
                    bounds,
                    osm_features["buildings"],
                    osm_features["roads"],
                )
                st_folium(
                    osm_map,
                    width="100%",
                    height=460,
                    returned_objects=[],
                    key=f"osm_features_map_{osm_button_id}",
                )
        else:
            st.info("No se encontraron edificios ni vías mapeados en el área consultada.")

    report_temporal = st.session_state.get("urban_temporal_comparison")
    report_temporal_change = (
        report_temporal.get("change")
        if report_temporal and report_temporal.get("context") == selection_context
        else None
    )
    report_maps = {
        "Clasificación urbana": result.get("urban_overlay_generado"),
        "Acuerdo/desacuerdo ESA y Esri": (
            source_comparison.get("overlay_generado") if source_comparison else None
        ),
        "Cambios temporales Esri": (
            report_temporal_change.get("overlay_generado") if report_temporal_change else None
        ),
    }
    report_html = build_urbanization_report_html(
        result,
        bbox,
        geometry=geometry,
        osm_features=osm_features,
        temporal_change=report_temporal_change,
        source_comparison=source_comparison,
        map_overlays=report_maps,
    )
    st.download_button(
        "⬇️ Descargar informe urbano (HTML)",
        data=report_html,
        file_name=f"informe_urbanizacion_{result['coleccion_stac']}_{year}.html",
        mime="text/html",
        key=f"urbanization_html_report_{result['coleccion_stac']}_{year}_{hashlib.sha1(selection_context[1].encode('utf-8')).hexdigest()[:10]}",
        help="Incluye metadatos, métricas, limitaciones y mapas temáticos embebidos; abre sin conexión.",
    )

    st.subheader("Manchas urbanas conectadas")
    if analysis["manchas_conectadas"] is None:
        st.warning(analysis["nota_manchas"])
    else:
        patch_columns = st.columns(3)
        patch_columns[0].metric("Manchas detectadas", f"{analysis['manchas_conectadas']:,}")
        patch_columns[1].metric("Mancha de mayor superficie", f"{analysis['mancha_mayor_ha']:,.2f} ha")
        patch_columns[2].metric("Conectividad", "8 vecinos")
        if analysis["manchas"]:
            st.dataframe(
                pd.DataFrame(analysis["manchas"][:20]),
                use_container_width=True,
                hide_index=True
            )
            st.caption(
                "La tabla muestra las 20 manchas mayores, con centroide aproximado. "
                "La exportación incluye hasta las 100 mayores."
            )
        else:
            st.info("No se detectaron celdas construidas en esta selección.")

    st.subheader("Distribución por cuadrícula")
    st.caption(analysis["nota_cuadricula"])
    st.dataframe(
        pd.DataFrame(analysis["cuadricula"]["sectores"]),
        use_container_width=True,
        hide_index=True
    )
    current_report = urbanization_results_csv({year: result})
    st.download_button(
        "⬇️ Descargar análisis urbano (CSV)",
        data=current_report,
        file_name=f"urbanizacion_{result['coleccion_stac']}_{year}.csv",
        mime="text/csv",
        key=f"urbanization_export_{result['coleccion_stac']}_{year}"
    )

    st.subheader("Evolución y expansión urbana (serie anual Esri)")
    st.caption(
        "El crecimiento se estima comparando Esri con Esri para evitar confundir diferencias entre proveedores "
        "con cambios ocurridos en el terreno. Los píxeles sin datos en cualquiera de los años se excluyen."
    )
    sources = cached_sources_catalog(tuple(bbox), st.session_state.get("stac_sync_version", 0))
    available_years = sorted(
        set(sources.get("io_lulc", {}).get("years", [])),
        key=int
    )
    if len(available_years) < 2:
        st.info("El catálogo no ofrece dos años Esri para esta selección.")
        return

    years_widget_id = hashlib.sha1(selection_context[1].encode("utf-8")).hexdigest()[:10]
    with st.form(f"urban_temporal_form_{years_widget_id}"):
        selected_years = st.multiselect(
            "Años a incluir en la evolución",
            options=available_years,
            default=[available_years[0], available_years[-1]],
            key=f"urban_years_{years_widget_id}",
            help="Elegí al menos dos años. Se compararán el primero y el último y se resumirán los años intermedios."
        )
        run_temporal = st.form_submit_button("Analizar evolución y cambios", type="primary")

    if run_temporal:
        ordered_years = sorted(set(selected_years), key=int)
        if len(ordered_years) < 2:
            st.error("Elegí al menos dos años para analizar la evolución.")
        else:
            cache = st.session_state.urban_temporal_cache
            if cache.get("context") != selection_context:
                cache = {"context": selection_context, "results": {}}
            try:
                with st.spinner(f"Procesando Esri para {len(ordered_years)} años..."):
                    year_results = {}
                    for selected_year in ordered_years:
                        year_result = cache["results"].get(selected_year)
                        if (
                            year_result is None
                            and result.get("coleccion_stac") == "io-lulc-annual-v02"
                            and year == selected_year
                            and os.path.exists(result.get("urban_mask_raster_generado", ""))
                        ):
                            year_result = result
                        if year_result is None:
                            year_result = classify_with_esa_worldcover(
                                bbox=bbox,
                                year=selected_year,
                                collection_id="io-lulc-annual-v02",
                                selection_geometry=geometry
                            )
                        if (
                            year_result.get("coleccion_stac") != "io-lulc-annual-v02"
                            or str(year_result.get("año_referencia")) != selected_year
                        ):
                            raise ValueError(
                                f"El catálogo devolvió una fuente o un año distinto al solicitado ({selected_year})."
                            )
                        mask_path = year_result.get("urban_mask_raster_generado")
                        if not mask_path or not os.path.exists(mask_path):
                            raise ValueError(f"No se generó la máscara urbana de Esri para {selected_year}.")
                        cache["results"][selected_year] = year_result
                        year_results[selected_year] = year_result

                    first_year, last_year = ordered_years[0], ordered_years[-1]
                    selection_hash = hashlib.sha256(repr(selection_context).encode("utf-8")).hexdigest()[:12]
                    change_path = OUTPUTS_DIR / (
                        f"urban_changes_esri_{first_year}_{last_year}_{selection_hash}.tif"
                    )
                    change = compare_urbanization_masks(
                        year_results[first_year]["urban_mask_raster_generado"],
                        year_results[last_year]["urban_mask_raster_generado"],
                        first_year,
                        last_year,
                        str(change_path)
                    )
                    st.session_state.urban_temporal_cache = cache
                    st.session_state.urban_temporal_comparison = {
                        "context": selection_context,
                        "years": ordered_years,
                        "change": change,
                    }
                    st.rerun()
            except Exception as exc:
                st.error(f"No se pudo completar la comparación temporal de urbanización: {exc}")

    temporal = st.session_state.get("urban_temporal_comparison")
    cache = st.session_state.urban_temporal_cache
    if temporal and temporal.get("context") == selection_context and cache.get("context") == selection_context:
        years = temporal["years"]
        year_results = {year_key: cache["results"][year_key] for year_key in years}
        trend_rows = [{
            "Año": year_key,
            "Superficie construida (ha)": year_results[year_key]["analisis_urbanizacion"]["construida_ha"],
            "Porcentaje construido": year_results[year_key]["analisis_urbanizacion"]["porcentaje_construido"],
        } for year_key in years]
        trend_frame = pd.DataFrame(trend_rows).set_index("Año")
        st.line_chart(trend_frame[["Superficie construida (ha)"]])
        st.line_chart(trend_frame[["Porcentaje construido"]])
        st.dataframe(trend_frame, use_container_width=True)

        change = temporal["change"]
        st.markdown(f"##### Cambio espacial entre {change['año_inicial']} y {change['año_final']}")
        change_columns = st.columns(4)
        change_columns[0].metric("Crecimiento neto", f"{change['crecimiento_neto_ha']:+,.2f} ha")
        change_columns[1].metric("Nueva urbanización", f"{change['nueva_urbanizacion_ha']:,.2f} ha")
        change_columns[2].metric("Urbanización perdida", f"{change['urbanizacion_perdida_ha']:,.2f} ha")
        change_columns[3].metric("Superficie común", f"{change['superficie_comun_ha']:,.1f} ha")
        st.caption(
            "Naranja: nuevo construido · Azul: celdas que dejaron de clasificarse como construidas. "
            "Es una transición de clase detectada por Esri, no una confirmación de obra o demolición en terreno."
        )
        if os.path.exists(change["overlay_generado"]):
            change_map_columns = st.columns(2)
            with change_map_columns[0]:
                st.markdown("###### Mapa de cambios")
                st.image(change["overlay_generado"], use_container_width=True)
            with change_map_columns[1]:
                st.markdown("###### Cambios sobre imágenes satelitales")
                satellite_change_map = _create_overlay_base_map(
                    change["overlay_generado"],
                    change["folium_bounds"],
                    "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
                    "Tiles &copy; Esri — Source: Esri, Maxar, Earthstar Geographics, and the GIS User Community",
                    "🛰️ Imágenes satelitales Esri",
                    f"🟠 Nuevo / 🔵 Perdido ({change['año_inicial']}–{change['año_final']})",
                    0.9,
                )
                change_map_id = hashlib.sha1(
                    f"{selection_context}_{change['año_inicial']}_{change['año_final']}".encode("utf-8")
                ).hexdigest()[:10]
                change_bounds = change["folium_bounds"]
                change_center = (
                    (change_bounds[0][0] + change_bounds[1][0]) / 2,
                    (change_bounds[0][1] + change_bounds[1][1]) / 2,
                )
                st_folium(
                    satellite_change_map,
                    width="100%",
                    height=420,
                    returned_objects=[],
                    key=f"urban_change_satellite_map_{change_map_id}",
                    center=change_center,
                    zoom=10,
                )
        st.checkbox(
            "Mostrar zonas nuevas/perdidas en el mapa principal",
            key="show_urban_change_overlay"
        )
        st.download_button(
            "⬇️ Descargar evolución, manchas y cuadrícula (CSV)",
            data=urbanization_results_csv(year_results, change),
            file_name=f"evolucion_urbanizacion_esri_{years[0]}_{years[-1]}.csv",
            mime="text/csv",
            key=f"urbanization_trend_export_{years[0]}_{years[-1]}"
        )


@st.dialog("🔬 Configurar y Ejecutar Clasificación", width="large")
def dialog_clasificacion():
    """Cuadro de diálogo modal para configurar y lanzar la clasificación del área seleccionada."""
    admin_info = cached_admin_location(tuple(st.session_state.current_bbox))
    loc_text = admin_info.get("texto_formateado", "Argentina")
    fuente_text = admin_info.get("fuente", "IGN Georef")
    dim_info = estimate_bbox_dimensions(st.session_state.current_bbox)
    sync_ver = st.session_state.get("stac_sync_version", 0)

    with st.spinner("Sincronizando catálogo STAC (años y fechas disponibles)..."):
        sources_info = cached_sources_catalog(tuple(st.session_state.current_bbox), sync_ver)

    st.markdown(
        f"""
        <div style="background-color: #f0fdf4; border: 1px solid #bbf7d0; border-left: 4px solid #16a34a; padding: 6px 12px; border-radius: 6px; margin-bottom: 8px; font-size: 0.88rem; color: #1e293b;">
            📍 <b>Rectángulo que rodea la selección (BBox):</b> <b>{dim_info['superficie_ha']:,.1f} ha</b> ({dim_info['total_pixeles']:,} píxeles de referencia de 10 m) &nbsp;|&nbsp; 🏛️ <b>Ubicación:</b> <span style="font-weight: 600; color: #15803d;">{loc_text}</span> <span style="color: #64748b; font-size: 0.78rem;">({fuente_text})</span>
        </div>
        """,
        unsafe_allow_html=True
    )
    st.caption(
        "El BBox es el rectángulo que rodea la forma que dibujaste. “10 m” es el tamaño aproximado de cada lado "
        "del píxel usado para estimar ese rectángulo; no es el tamaño de tu selección. En polígonos, el BBox puede "
        "incluir zonas de afuera: se usa para limitar la consulta, pero las estadísticas y el mapa se recortan al "
        "contorno. El análisis DEM usa píxeles de 30 m."
    )

    # Barra de estado de sincronización STAC + botón manual de refresco
    col_sync_info, col_sync_btn = st.columns([2.7, 1.1])
    stac_badge = "🟢 STAC Online" if sources_info.get("stac_online") else "🟡 Modo Caché Local"
    s2_last = sources_info.get("sentinel2", {}).get("latest_scene_date", "N/A")
    col_sync_info.caption(
        f"📡 **{stac_badge}** | Sincronizado: `{sources_info.get('synced_at')}` | "
        f"Última escena S2 en zona: `{s2_last}`"
    )
    st.caption(
        "El catálogo de datos muestra qué mapas y escenas existen para esta zona. Sincronizarlo actualiza esa lista; "
        "el análisis se ejecuta recién cuando elegís una opción y presionás el botón correspondiente."
    )
    if col_sync_btn.button("🔄 Sincronizar fuentes STAC", use_container_width=True, help="Consulta en vivo Microsoft Planetary Computer STAC para actualizar años y fechas disponibles"):
        st.session_state.stac_sync_version = sync_ver + 1
        cached_sources_catalog.clear()
        st.rerun()

    st.markdown("##### Paso 1: ¿Qué querés conocer del terreno?")
    engine_choice = st.radio(
        "Elegí el tipo de resultado:",
        options=[
            "🗺️ Tipos de cobertura del suelo (mapa de categorías: ESA WorldCover / Esri)",
            "🌿 Estado de la vegetación en una fecha (Sentinel-2 y NDVI)"
        ],
        index=0
    )

    if "Tipos de cobertura" in engine_choice:
        st.info(
            "**Cobertura del suelo:** usa un mapa anual ya clasificado para estimar categorías como cultivos, "
            "vegetación, suelo desnudo, agua o áreas construidas. Elegí este modo para conocer qué tipos de "
            "cobertura hay en el área; no representa una observación de un día exacto."
        )
    else:
        st.info(
            "**Vegetación por fecha:** procesa una escena Sentinel-2 puntual y calcula el NDVI con las bandas "
            "roja (B04) e infrarroja cercana (B08). Agrupa los píxeles en vegetación activa, suelo desnudo/barbecho "
            "y agua; no identifica por sí solo el cultivo ni su especie. Nubes, sombras y píxeles inválidos se "
            "filtran con la banda de calidad SCL."
        )

    # ---------------------------------------------------------
    # RAMA A: MODELO IA DEEP LEARNING (ESA WORLDCOVER + ESRI 10M LULC)
    # ---------------------------------------------------------
    if "Tipos de cobertura" in engine_choice:
        st.markdown("---")
        st.markdown("##### Paso 2: Elegí el mapa y el año")
        col_src, col_yr = st.columns([1.6, 1.0])
        ai_collection_map = {
            "🌎 Esri / Impact Observatory 10m Annual LULC (Serie Anual Multitemporal)": "io-lulc-annual-v02",
            "🌍 ESA WorldCover 10m (ESA/VITO - Alta Precisión Taxonómica)": "esa-worldcover",
        }
        selected_ai_label = col_src.selectbox(
            "🛰️ ¿Qué mapa querés usar?",
            options=list(ai_collection_map.keys()),
            index=0,
            help="Esri ofrece una serie anual; ESA WorldCover ofrece mapas para años específicos. La descripción de abajo resume cada opción."
        )
        chosen_coll_id = ai_collection_map[selected_ai_label]

        if chosen_coll_id == "esa-worldcover":
            available_ai_years = sources_info.get("esa_worldcover", {}).get("years", ["2021", "2020"])
            info_msg = (
                f"💡 **ESA WorldCover:** mapa anual global de cobertura del suelo con 11 clases (ESA/VITO). "
                f"Elegilo para consultar uno de los años disponibles de esta colección. "
                f"Años disponibles para esta zona: `{', '.join(available_ai_years)}`."
            )
        else:
            available_ai_years = sources_info.get("io_lulc", {}).get("years", ["2023", "2022", "2021", "2020", "2019", "2018", "2017"])
            info_msg = (
                f"💡 **Esri / Impact Observatory:** serie de mapas anuales en 9 clases, útil para comparar años "
                f"disponibles. No es una escena de una fecha puntual. "
                f"Años disponibles para esta zona: `{', '.join(available_ai_years)}`."
            )

        wc_year = col_yr.selectbox(
            "📅 Año del mapa:",
            available_ai_years,
            index=0,
            help="Solo aparecen los años disponibles para la colección y el área elegidas."
        )
        st.info(info_msg)

        st.markdown("<br>", unsafe_allow_html=True)
        short_model_btn = "ESA WorldCover" if chosen_coll_id == "esa-worldcover" else "Esri 10m Annual LULC"
        if st.button(
            f"🚀 Analizar cobertura: {short_model_btn} ({wc_year})",
            type="primary",
            use_container_width=True,
            help="Consulta el mapa anual seleccionado y calcula las clases dentro del área dibujada."
        ):
            with st.spinner(f"Ejecutando inferencia de {short_model_btn} (10m) para el año {wc_year}..."):
                try:
                    res = classify_with_esa_worldcover(
                        bbox=st.session_state.current_bbox,
                        year=wc_year,
                        collection_id=chosen_coll_id,
                        selection_geometry=st.session_state.drawn_geometry
                    )
                    st.session_state.classification_result = res
                    result_collection = res.get("coleccion_stac")
                    if result_collection in {"esa-worldcover", "io-lulc-annual-v02"}:
                        comparison_context = _landcover_comparison_context(
                            st.session_state.current_bbox,
                            st.session_state.drawn_geometry,
                            res.get("año_referencia", wc_year)
                        )
                        if st.session_state.landcover_comparison_context != comparison_context:
                            st.session_state.landcover_comparison_results = {}
                            st.session_state.landcover_comparison_context = comparison_context
                        st.session_state.landcover_comparison_results[result_collection] = res
                    st.session_state.map_version += 1
                    if res.get("folium_bounds"):
                        st.session_state.fit_bounds_target = res["folium_bounds"]
                    st.rerun()
                except Exception as e:
                    st.error(f"Error al ejecutar modelo de IA ({short_model_btn}): {e}")

    # ---------------------------------------------------------
    # RAMA B: RADIOMETRÍA SENTINEL-2 L2A (AÑO DINÁMICO + RANGO PERSONALIZADO)
    # ---------------------------------------------------------
    else:
        st.markdown("---")
        st.markdown("##### Paso 2: Elegí cuándo observar")

        s2_meta = sources_info.get("sentinel2", {})
        dynamic_s2_years = s2_meta.get("years", [str(y) for y in range(datetime.date.today().year, 2016, -1)])
        today_dt = datetime.date.today()
        min_dt_allowed = datetime.date(2017, 1, 1)

        search_mode = st.radio(
            "¿Cómo querés buscar escenas?",
            options=[
                "📅 Buscar dentro de un año",
                "📆 Elegir un rango de fechas"
            ],
            horizontal=True,
            index=0
        )

        if "año" in search_mode:
            st.caption(
                "Busca escenas entre enero y diciembre del año elegido. La nubosidad es el porcentaje informado "
                "para la escena completa, no una garantía de cielo despejado en cada píxel del polígono."
            )
            col_hist1, col_hist2, col_hist3 = st.columns([1, 1, 1])
            hist_year = col_hist1.selectbox(
                "Año:",
                dynamic_s2_years,
                index=0,
                help="Años disponibles en el catálogo para el área seleccionada."
            )
            max_clouds = col_hist2.slider(
                "Nubosidad máxima de escena (%):",
                0.0,
                50.0,
                15.0,
                5.0,
                help="Filtra escenas según la nubosidad general informada por el catálogo. La máscara SCL filtra nubes y sombras a nivel de píxel."
            )
            limite_escenas = col_hist3.selectbox(
                "Escenas a mostrar como máximo:",
                [5, 10, 15, 25],
                index=1,
                help="Limita la cantidad de opciones que se buscan; luego elegís una escena para procesar."
            )
            date_range_query = f"{hist_year}-01-01/{hist_year}-12-31"
            period_label = f"el año {hist_year}"
        else:
            st.caption(
                "Busca escenas entre las dos fechas indicadas. Usá un período más amplio si no aparecen escenas "
                "con la nubosidad máxima elegida."
            )
            col_d1, col_d2, col_d3, col_d4 = st.columns([1.05, 1.05, 1.0, 0.8])
            default_start = max(min_dt_allowed, today_dt - datetime.timedelta(days=120))
            start_date_val = col_d1.date_input(
                "Fecha Desde:",
                value=default_start,
                min_value=min_dt_allowed,
                max_value=today_dt
            )
            end_date_val = col_d2.date_input(
                "Fecha Hasta:",
                value=today_dt,
                min_value=min_dt_allowed,
                max_value=today_dt
            )
            max_clouds = col_d3.slider(
                "Nubosidad máxima de escena (%):",
                0.0,
                50.0,
                15.0,
                5.0,
                help="Filtra escenas según la nubosidad general informada por el catálogo. La máscara SCL filtra nubes y sombras a nivel de píxel."
            )
            limite_escenas = col_d4.selectbox(
                "Escenas a mostrar como máximo:",
                [5, 10, 15, 25],
                index=1,
                help="Limita la cantidad de opciones que se buscan; luego elegís una escena para procesar."
            )

            if start_date_val > end_date_val:
                st.warning("⚠️ La 'Fecha Desde' no puede ser posterior a la 'Fecha Hasta'. Se ajustó automáticamente.")
                start_date_val = end_date_val

            date_range_query = f"{start_date_val.strftime('%Y-%m-%d')}/{end_date_val.strftime('%Y-%m-%d')}"
            period_label = f"el período {start_date_val.strftime('%Y-%m-%d')} a {end_date_val.strftime('%Y-%m-%d')}"

        with st.spinner(f"Consultando catálogo STAC para escenas en {period_label}..."):
            real_scenes = search_real_scenes(
                bbox=st.session_state.current_bbox,
                date_range=date_range_query,
                max_cloud=max_clouds,
                limit=limite_escenas
            )

        if not real_scenes:
            st.warning(f"No se encontraron escenas con menos del {max_clouds}% de nubes en {period_label}. Probá ampliando el rango de fechas o aumentando el umbral de nubes.")
        
        options_dict = {
            f"📅 {s['fecha']} | {s['satelite']} (Nubes: {s['cobertura_nubes_pct']}%)": s
            for s in real_scenes
        }

        selected_label = st.selectbox(
            "Paso 3: Seleccioná una escena para analizar:",
            options=list(options_dict.keys()),
            index=0 if options_dict else None,
            help="Cada opción corresponde a una fecha y un satélite. Se procesa una sola escena por ejecución."
        )

        col_s2_1, col_s2_2 = st.columns([1, 1])
        ndvi_thresh = col_s2_1.slider(
            "Umbral para llamar “vegetación activa” (NDVI):",
            0.20,
            0.60,
            0.35,
            0.05,
            help="Un umbral más bajo clasifica más píxeles como vegetación activa; uno más alto exige una señal vegetal más intensa. NDVI < 0,05 se agrupa como agua."
        )

        if selected_label:
            selected_scene = options_dict[selected_label]
            col_s2_2.info(
                f"📅 **Fecha:** `{selected_scene['fecha']}`\n"
                f"🛰️ **Satélite:** `{selected_scene['satelite']}`\n"
                f"☁️ **Nubosidad de la escena:** `{selected_scene['cobertura_nubes_pct']}%`"
            )

            st.markdown("<br>", unsafe_allow_html=True)
            if st.button(
                f"🚀 Analizar vegetación de esta escena ({selected_scene['fecha']})",
                type="primary",
                use_container_width=True,
                help="Calcula NDVI y clasifica píxeles válidos dentro del área seleccionada."
            ):
                with st.spinner(f"Descargando bandas COG para la fecha {selected_scene['fecha']}..."):
                    try:
                        res = fetch_and_classify_real_scene(
                            item_id=selected_scene["id"],
                            bbox=st.session_state.current_bbox,
                            ndvi_threshold=ndvi_thresh,
                            selection_geometry=st.session_state.drawn_geometry
                        )
                        st.session_state.classification_result = res
                        st.session_state.map_version += 1
                        if res.get("folium_bounds"):
                            st.session_state.fit_bounds_target = res["folium_bounds"]
                        st.rerun()
                    except Exception as e:
                        st.error(f"Error al procesar la imagen satelital: {e}")


@st.dialog("🛡️ Auditoría: Agent Harness, Ciberseguridad, Sandbox y Contenedores", width="large")
def dialog_harness_seguridad():
    """Panel interactivo de auditoría de Ingeniería de IA para la Diplomatura ISBIA."""
    sec_info = get_security_and_sandbox_status()
    st.markdown(
        """
        <div style="background-color: #f8fafc; border: 1px solid #cbd5e1; border-left: 4px solid #0284c7; padding: 10px 14px; border-radius: 6px; margin-bottom: 12px; font-size: 0.88rem; color: #1e293b;">
            <b>Arquitectura de Capas Desacopladas (ISBIA - FCEFyN UNC):</b> El núcleo del agente <code>GeoReActAgent</code> se encuentra envuelto por cuatro capas de ingeniería que garantizan control determinístico, ciberseguridad y aislamiento en la nube.
        </div>
        """,
        unsafe_allow_html=True
    )

    c1, c2 = st.columns(2)
    with c1:
        st.markdown("##### 🛡️ 1. Ciberseguridad (OWASP LLM Top 10)")
        st.caption(f"• **Input Guardrail:** {sec_info['input_guardrail']}")
        st.caption(f"• **Output Guardrail:** {sec_info['output_guardrail']}")
        st.markdown("##### ⚙️ 2. Agent Harness (Orquestación & Eval)")
        st.caption("• **Runtime Harness:** Control de bucle (`max_steps=7`), parser Regex determinista, telemetría de latencia y motor de contingencia local.")
    with c2:
        st.markdown("##### 🔒 3. Sandbox de Ejecución")
        st.caption(f"• **Sandbox de Herramientas:** {sec_info['tool_sandbox']}")
        st.caption(f"• **Cuota Máx. de Superficie RAM:** `{sec_info['sandbox_max_area_ha']:,.0f} ha` por consulta satelital COG.")
        st.markdown("##### 📦 4. Contenedores (Cloud / Docker)")
        st.caption("• **Despliegue Dual:** Contenedor Linux aislado en *Streamlit Cloud* + especificación `Dockerfile` (`non-root appuser`, `mem_limit: 2g`) para servidores de INTA.")

    st.markdown("---")
    st.markdown("#### 📊 Telemetría en Vivo de la Sesión Actual (Runtime Harness)")
    sess_m = getattr(st.session_state.agent, "session_metrics", {}) or {}
    q_cnt = sess_m.get("queries_count", 0)
    avg_lat = round(sess_m.get("total_latency_ms", 0.0) / q_cnt, 1) if q_cnt > 0 else 0.0
    sm1, sm2, sm3, sm4 = st.columns(4)
    sm1.metric("💬 Consultas Sesión", f"{q_cnt}")
    sm2.metric("🪙 Tokens Consumidos", f"{sess_m.get('total_tokens', 0):,}", f"Prompt: {sess_m.get('prompt_tokens', 0):,} | Out: {sess_m.get('completion_tokens', 0):,}")
    sm3.metric("⏱️ Latencia Media", f"{avg_lat} ms")
    sm4.metric("🛠️ Tools / Bloqueos", f"{sess_m.get('tools_invoked', 0)} tools", f"{sess_m.get('security_blocks', 0)} bloqueos")

    st.markdown("---")
    st.markdown("#### 🧪 Banco de Pruebas Automatizado (*Agent Evaluation Harness*)")
    st.caption("Ejecuta en vivo el *Golden Dataset* (6 casos de prueba) para verificar selección de herramientas, cumplimiento del protocolo ReAct, bloqueo de *Prompt Injection* y frenado del *Sandbox* ante sobrecarga de memoria o *Path Traversal*.")

    if st.button("▶️ Ejecutar Batería de Pruebas (Eval Harness & Seguridad)", type="primary", use_container_width=True):
        with st.spinner("Ejecutando Golden Dataset sobre el Agente y las capas de Seguridad/Sandbox..."):
            st.session_state.harness_report = run_evaluation_harness(use_deterministic_mode=True)

    if st.session_state.get("harness_report"):
        rep = st.session_state.harness_report
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("✅ Casos Aprobados", f"{rep['aprobados']}/{rep['total_tests']}")
        m2.metric("🎯 Tasa de Éxito", f"{rep['tasa_exito_pct']}%")
        m3.metric("📐 Protocolo ReAct", f"{rep['cumplimiento_protocolo_pct']}%")
        m4.metric("⚡ Latencia Media", f"{rep['latencia_promedio_ms']} ms")

        table_rows = []
        for item in rep["detalle_casos"]:
            table_rows.append({
                "ID": item["id"],
                "Categoría Evaluada": item["categoria"],
                "Prueba": item["nombre"],
                "Acción / Capa": item["herramienta_invocada"],
                "Latencia": f"{item['latencia_ms']} ms",
                "Resultado": item["estado"]
            })
        st.table(table_rows)


@st.dialog("🔑 Gestor de Claves de Acceso y Auditoría de Usuarios", width="large")
def dialog_gestor_claves():
    """Panel de administración (exclusivo rol Admin) para crear, revocar y auditar claves de acceso."""
    st.markdown(
        """
        <div style="background-color: #f0f9ff; border: 1px solid #bae6fd; border-left: 4px solid #0284c7; padding: 8px 12px; border-radius: 6px; margin-bottom: 12px; font-size: 0.86rem; color: #0f172a;">
            🔐 <b>Seguridad Criptográfica (SHA-256 + Salt):</b> Las claves que generes se almacenan hasheadas de forma irreversible en <code>data/access_keys_store.json</code>. Entregá la clave en texto únicamente al destinatario autorizado.
        </div>
        """,
        unsafe_allow_html=True
    )

    tab_new, tab_list, tab_audit = st.tabs([
        "➕ Emitir Nueva Clave",
        "📋 Claves Emitidas (Activar / Revocar)",
        "🕵️ Historial de Ingresos"
    ])

    with tab_new:
        st.markdown("##### Crear nueva credencial de acceso")
        with st.form("form_create_access_key", clear_on_submit=True):
            c_f1, c_f2 = st.columns([1.4, 1.0])
            new_label = c_f1.text_input(
                "Nombre o Destinatario:",
                placeholder="Ej: Tribunal Docente ISBIA / Compañero Grupo 6..."
            )
            new_role = c_f2.selectbox(
                "Nivel de Permiso (RBAC):",
                options=["usuario", "admin"],
                format_func=lambda r: "👤 Usuario / Evaluador (Uso de App sin ver API Keys)" if r == "usuario" else "👑 Administrador (Acceso Total + Gestor de Claves)"
            )
            c_f3, c_f4 = st.columns([1.4, 1.0])
            new_raw_key = c_f3.text_input(
                "Clave a entregar (mín. 5 caracteres):",
                placeholder="Ej: ISBIA-EVAL-2026"
            )
            new_quota = c_f4.number_input(
                "Cuota máx. consultas LLM por sesión:",
                min_value=5,
                max_value=500,
                value=30,
                step=5
            )
            btn_create = st.form_submit_button("🔑 Registrar y Activar Clave", type="primary", use_container_width=True)

        if btn_create:
            ok, msg = create_access_key(
                label=new_label,
                raw_key=new_raw_key,
                role=new_role,
                max_queries_session=int(new_quota)
            )
            if ok:
                st.success(f"{msg}\n\n📋 **Clave para entregar:** `{new_raw_key.strip()}`")
            else:
                st.error(msg)

    with tab_list:
        keys_data = list_access_keys()
        st.markdown(f"##### Claves Registradas ({len(keys_data)})")
        for k in keys_data:
            k_id = k["id"]
            is_act = k.get("active", True)
            badge_est = "🟢 ACTIVA" if is_act else "🔴 REVOCADA"
            role_badge = "👑 Admin" if k.get("role") == "admin" else "👤 Usuario"
            with st.container(border=True):
                col_k1, col_k2, col_k3 = st.columns([2.2, 1.1, 1.1])
                with col_k1:
                    st.markdown(f"**{k['label']}** &nbsp; (`{k_id}`)")
                    st.caption(
                        f"{badge_est} | Rol: **{role_badge}** | Pista: `{k.get('key_hint')}` | "
                        f"Cuota: `{k.get('max_queries_session', 30)}` consultas | "
                        f"Ingresos: `{k.get('login_count', 0)}` (Último: {k.get('last_login', 'Nunca')})"
                    )
                with col_k2:
                    if not k.get("is_master"):
                        btn_lbl = "⏸️ Revocar / Pausar" if is_act else "▶️ Reactivar Clave"
                        if st.button(btn_lbl, key=f"tog_{k_id}", use_container_width=True):
                            ok_t, msg_t = toggle_access_key(k_id)
                            if ok_t:
                                st.toast(msg_t)
                                st.rerun()
                            else:
                                st.warning(msg_t)
                    else:
                        st.caption("🔒 *Clave Maestra*")
                with col_k3:
                    if not k.get("is_master"):
                        if st.button("🗑️ Eliminar", key=f"del_{k_id}", use_container_width=True):
                            ok_d, msg_d = delete_access_key(k_id)
                            if ok_d:
                                st.toast(msg_d)
                                st.rerun()
                            else:
                                st.warning(msg_d)
                    else:
                        with st.popover("✏️ Cambiar Clave", use_container_width=True):
                            new_master_pw = st.text_input("Nueva clave Admin:", type="password", key=f"pw_{k_id}")
                            if st.button("Guardar", key=f"sav_{k_id}", type="primary", use_container_width=True):
                                ok_u, msg_u = update_master_or_key_password(k_id, new_master_pw)
                                if ok_u:
                                    st.success(msg_u)
                                else:
                                    st.error(msg_u)

    with tab_audit:
        logs = get_audit_log()
        st.markdown("##### Registro de Eventos de Seguridad e Ingresos")
        if not logs:
            st.info("Aún no se registran eventos en el historial.")
        else:
            st.table(logs[:20])


# Fecha y hora de compilación / última actualización del archivo
app_mtime = os.path.getmtime(__file__)
last_update_str = datetime.datetime.fromtimestamp(app_mtime).strftime("%d/%m/%Y %H:%M:%S")

# Inicializar estado de sesión
# Punto de inicio por defecto: Laguna Mar Chiquita (Mar de Ansenuza), Córdoba, Argentina
MAR_CHIQUITA_CENTER = [-30.60, -62.65]
MAR_CHIQUITA_ZOOM = 9

if "agent" not in st.session_state:
    st.session_state.agent = GeoReActAgent(registry=default_registry)
elif getattr(st.session_state.agent, "last_error", None) or "Qwen/Qwen" in str(getattr(st.session_state.agent, "model", "")) or "llama-3.3" in str(getattr(st.session_state.agent, "model", "")):
    # Re-inicializar si se actualizó el archivo .env a Groq
    st.session_state.agent.last_error = None
    st.session_state.agent.client = st.session_state.agent._init_client()
if "chat_history" not in st.session_state:
    st.session_state.chat_history = []
if "classification_result" not in st.session_state:
    st.session_state.classification_result = None
if "landcover_comparison_results" not in st.session_state:
    st.session_state.landcover_comparison_results = {}
if "landcover_comparison_context" not in st.session_state:
    st.session_state.landcover_comparison_context = None
if "urban_temporal_cache" not in st.session_state:
    st.session_state.urban_temporal_cache = {"context": None, "results": {}}
if "urban_temporal_comparison" not in st.session_state:
    st.session_state.urban_temporal_comparison = None
if "drainage_result" not in st.session_state:
    st.session_state.drainage_result = None
if "current_bbox" not in st.session_state:
    st.session_state.current_bbox = DEFAULT_BBOX
if "map_center" not in st.session_state:
    st.session_state.map_center = MAR_CHIQUITA_CENTER
if "map_zoom" not in st.session_state:
    st.session_state.map_zoom = MAR_CHIQUITA_ZOOM
if "map_version" not in st.session_state:
    st.session_state.map_version = 0
if "fit_bounds_target" not in st.session_state:
    st.session_state.fit_bounds_target = None
if "drawn_geometry" not in st.session_state:
    st.session_state.drawn_geometry = None
if "last_searched_location" not in st.session_state:
    st.session_state.last_searched_location = None
if "auth_user" not in st.session_state:
    st.session_state.auth_user = None
if "failed_login_attempts" not in st.session_state:
    st.session_state.failed_login_attempts = 0
if "user_queries_used" not in st.session_state:
    st.session_state.user_queries_used = 0

# -------------------------------------------------------------
# PANTALLA DE SEGURIDAD / LOGIN (GATEKEEPER DE ACCESO)
# -------------------------------------------------------------
if st.session_state.auth_user is None:
    st.markdown("<br>", unsafe_allow_html=True)
    _, col_login, _ = st.columns([1.0, 1.4, 1.0])
    with col_login:
        with st.container(border=True):
            logo_path = Path(__file__).resolve().parent / "logo diplo.png"
            if logo_path.exists():
                st.image(str(logo_path), width=220)
            st.markdown("### 🔒 Control de Acceso — TFI Grupo_6_2026")
            st.caption(
                "**Diplomatura Universitaria en Ingeniería de Soluciones Basadas en IA (ISBIA) - Lidesia**  \n"
                "FCEFyN — Universidad Nacional de Córdoba (UNC) / INTA"
            )
            st.markdown(
                """
                <div style="background-color: #f8fafc; border: 1px solid #cbd5e1; border-left: 4px solid #0f172a; padding: 8px 12px; border-radius: 6px; margin-bottom: 14px; font-size: 0.85rem; color: #334155;">
                    🛡️ <b>Acceso Protegido:</b> Esta plataforma contiene desarrollos académicos del <b>Grupo_6_2026</b> y conexión en vivo a modelos de IA y catálogos satelitales. Ingresá la <b>Clave de Acceso</b> provista por el administrador del proyecto.
                </div>
                """,
                unsafe_allow_html=True
            )

            if st.session_state.failed_login_attempts >= MAX_FAILED_ATTEMPTS:
                st.error(
                    f"⛔ **Bloqueo Preventivo Anti-Fuerza Bruta:** Se superó el límite de {MAX_FAILED_ATTEMPTS} intentos fallidos en esta sesión. "
                    "Recargá la página o contactá al administrador del Grupo 6."
                )
            else:
                with st.form("gatekeeper_login_form", clear_on_submit=False):
                    access_key_input = st.text_input(
                        "🔑 Clave de Acceso Autorizada:",
                        type="password",
                        placeholder="Ingresá tu clave (ej. ADMIN-G6-2026 o clave asignada)..."
                    )
                    submit_login = st.form_submit_button("🔓 Verificar e Ingresar a la Plataforma", type="primary", use_container_width=True)

                if submit_login:
                    ok_auth, msg_auth, user_data = verify_access_key(access_key_input)
                    if ok_auth and user_data:
                        st.session_state.auth_user = user_data
                        st.session_state.failed_login_attempts = 0
                        st.session_state.user_queries_used = 0
                        st.rerun()
                    else:
                        st.session_state.failed_login_attempts += 1
                        rem = MAX_FAILED_ATTEMPTS - st.session_state.failed_login_attempts
                        st.error(f"{msg_auth} (Intentos restantes: {rem})")

            st.caption("🔐 *Autenticación verificada mediante Hash Criptográfico SHA-256 + Control de Cuota por Sesión.*")
    st.stop()

current_user = st.session_state.auth_user
is_admin_user = current_user.get("role") == "admin"

# -------------------------------------------------------------
# SIDEBAR: PERFIL DE SESIÓN, GESTOR DE CLAVES Y CONFIGURACIÓN LLM
# -------------------------------------------------------------
with st.sidebar:
    role_icon = "👑 Administrador" if is_admin_user else "👤 Evaluador / Usuario"
    max_q = current_user.get("max_queries_session", 30)
    used_q = st.session_state.user_queries_used
    st.markdown(
        f"""
        <div style="background-color: #f0fdf4; border: 1px solid #bbf7d0; border-left: 4px solid #16a34a; padding: 8px 10px; border-radius: 6px; margin-bottom: 8px; font-size: 0.80rem; color: #1e293b;">
            🔓 <b>Sesión Activa:</b> {current_user.get('label')}<br>
            🏷️ <b>Nivel:</b> <code>{role_icon}</code> &nbsp;|&nbsp; 💬 <b>Cuota LLM:</b> <code>{used_q}/{max_q}</code>
        </div>
        """,
        unsafe_allow_html=True
    )
    col_auth_b1, col_auth_b2 = st.columns([1.3, 1.0])
    if is_admin_user:
        if col_auth_b1.button("🔑 Gestor Claves", use_container_width=True, type="primary"):
            dialog_gestor_claves()
        if col_auth_b2.button("🚪 Salir", use_container_width=True):
            st.session_state.auth_user = None
            st.rerun()
    else:
        if st.button("🚪 Cerrar Sesión Segura", use_container_width=True):
            st.session_state.auth_user = None
            st.rerun()

    st.markdown("---")
    st.header("⚙️ Configuración del Sistema")
    
    if is_admin_user:
        with st.expander("🤖 Conexión al Modelo LLM (Admin)", expanded=True):
            st.markdown(
                "Configurá tu clave en **Streamlit Secrets** (`GROQ_API_KEY`, `HF_TOKEN` o `OPENAI_API_KEY`) o ingresala aquí:"
            )
            provider_choice = st.selectbox(
                "Proveedor LLM:",
                ["Automático (Secrets / .env)", "Groq (Gratuito y Ultrarrápido)", "Hugging Face Router", "OpenAI"],
                index=0
            )
            
            user_key = st.text_input(
                "API Key / Token:",
                type="password",
                placeholder="gsk_... / hf_... / sk-...",
                help="Pegá tu clave de Groq (gsk_...), Hugging Face (hf_...) u OpenAI (sk-...)."
            )
            
            default_m = st.session_state.agent.model or "openai/gpt-oss-120b"
            if "Groq" in provider_choice and "Qwen/Qwen" in default_m:
                default_m = "openai/gpt-oss-120b"
            elif "OpenAI" in provider_choice and "Qwen/Qwen" in default_m:
                default_m = "gpt-4o-mini"

            custom_model = st.text_input(
                "Modelo:",
                value=default_m,
                help="Groq: openai/gpt-oss-120b, qwen/qwen3.8-27b | HuggingFace: Qwen/Qwen2.5-72B-Instruct | OpenAI: gpt-4o-mini"
            )
            
            if st.button("🔌 Conectar / Actualizar LLM", use_container_width=True, type="primary"):
                st.session_state.agent.last_error = None
                st.session_state.agent.client = st.session_state.agent._init_client(
                    custom_key=user_key if user_key else None,
                    custom_provider=provider_choice if provider_choice != "Automático (Secrets / .env)" else None,
                    custom_model=custom_model if custom_model else None
                )
                st.rerun()
    else:
        st.caption("🔒 *La configuración de API Keys del proveedor LLM está protegida y administrada por el Grupo 6.*")

    # Estado de Conexión en Sidebar
    if getattr(st.session_state.agent, "last_error", None):
        st.warning(f"⚠️ **Aviso de Cuota LLM (402/API):** Se agotaron los créditos gratuitos del proveedor externo. **El Asistente activó automáticamente el Motor Local de Contingencia** para responder sin interrupciones.")
    elif st.session_state.agent.client is not None:
        st.success(f"🟢 **LLM Conectado:** `{st.session_state.agent.model}`")
    else:
        st.warning("🟡 **Modo Local:** Sin API Key activa.\n\n*Podés ingresar tu token en esta barra lateral o agregar `GROQ_API_KEY` / `HF_TOKEN` en Secrets.*")
    
    st.markdown("---")
    st.markdown("### 🛡️ Ingeniería de IA (ISBIA)")
    st.caption("Capas activas: **Agent Harness**, **Guardrails OWASP**, **Sandbox COG** y **Contenedor**.")
    sess_side = getattr(st.session_state.agent, "session_metrics", {}) or {}
    if sess_side.get("queries_count", 0) > 0:
        q_c = sess_side["queries_count"]
        avg_l = round(sess_side.get("total_latency_ms", 0.0) / q_c, 1)
        st.markdown(
            f"""
            <div style="background-color: #f8fafc; border: 1px solid #e2e8f0; border-radius: 6px; padding: 6px 10px; margin-bottom: 8px; font-size: 0.78rem; color: #334155;">
                📊 <b>Telemetría de Sesión:</b><br>
                • 🪙 <b>Tokens Totales:</b> <code>{sess_side.get('total_tokens', 0):,}</code> <i>(In: {sess_side.get('prompt_tokens', 0):,} / Out: {sess_side.get('completion_tokens', 0):,})</i><br>
                • ⏱️ <b>Latencia Media:</b> <code>{avg_l} ms</code> ({q_c} consultas)<br>
                • 🛠️ <b>Tools Invocadas:</b> <code>{sess_side.get('tools_invoked', 0)}</code> | 🛡️ <b>Bloqueos:</b> <code>{sess_side.get('security_blocks', 0)}</code>
            </div>
            """,
            unsafe_allow_html=True
        )
    if st.button("🛡️ Auditoría: Harness & Seguridad", use_container_width=True):
        dialog_harness_seguridad()

    st.markdown("---")
    st.markdown("### 📡 Catálogo Satelital STAC")
    sync_ver_side = st.session_state.get("stac_sync_version", 0)
    st.caption(
        "Sincronización dinámica con **Microsoft Planetary Computer** "
        "(`sentinel-2-l2a`, `esa-worldcover`, `io-lulc-annual-v02`)."
    )
    if st.button("🔄 Sincronizar fuentes STAC", key="btn_sync_sidebar", use_container_width=True):
        st.session_state.stac_sync_version = sync_ver_side + 1
        cached_sources_catalog.clear()
        with st.spinner("Actualizando colecciones y fechas desde STAC..."):
            s_cat = cached_sources_catalog(tuple(st.session_state.current_bbox), st.session_state.stac_sync_version)
        st.toast(
            f"✅ Fuentes sincronizadas ({s_cat.get('synced_at')}) | "
            f"Esri LULC: {s_cat['io_lulc']['years'][0]}–{s_cat['io_lulc']['years'][-1]} | "
            f"S2: hasta {s_cat['sentinel2']['latest_scene_date']}"
        )
        st.rerun()

    st.markdown("---")
    st.markdown("### 📚 Acerca del Proyecto")
    st.markdown(
        "- **Diplomatura:** ISBIA - Lidesia - UNC\n"
        "- **Grupo:** 6 (2026)\n"
        "- **Datos:** STAC Microsoft Planetary Computer\n"
        "- **Modelos:** ESA WorldCover 10m, Esri Annual LULC 10m & Copernicus DEM 30m"
    )

# Encabezado y Subtítulo enriquecido con Stack Tecnológico y Timestamp de Compilación
st.title("🛰️ TFI_Grupo_6_2026: Clasificación de Coberturas del suelo con Agentes IA")
st.caption(f"⏱️ **Última compilación / actualización:** `{last_update_str}` | Diplomatura Universitaria ISBIA - Lidesia - FCEFyN (UNC) / Grupo_6_2026")
st.caption("🧩 **Arquitectura & Stack:** **Frontend:** Streamlit + Folium (GIS) | **Datos & Teledetección:** STAC API (Planetary Computer) & Rasterio (COGs) | **Agente Inteligente:** ReAct (*Reasoning + Acting*) + RAG Documental Local | **Modelos:** ESA WorldCover 10m (Deep Learning CNN), Sentinel-2 MSI & Copernicus DEM 30m (Hidrología)")

col_left, col_right = st.columns([1.22, 1.0], gap="large")

# -------------------------------------------------------------
# COLUMNA IZQUIERDA: MAPA INTERACTIVO Y CLASIFICACIÓN CON IA
# -------------------------------------------------------------
with col_left:
    st.subheader("1. 🗺️ Delimitación Territorial sobre el Mapa (Visor Satelital)")
    st.markdown(
        "Posicioná rápidamente el visor buscando tu localidad o paraje, o navegá libremente por el mapa. "
        "Luego trazá un **rectángulo o polígono** para definir tu área de análisis:"
    )

    # ---------------------------------------------------------
    # BUSCADOR RÁPIDO DE POSICIONAMIENTO EN ARGENTINA (IGN GEOREF)
    # ---------------------------------------------------------
    with st.form(key="geo_search_form", clear_on_submit=False):
        col_s_input, col_s_btn = st.columns([3.3, 1.2])
        query_input = col_s_input.text_input(
            "Buscar localidad, departamento o paraje en Argentina:",
            placeholder="🔍 Ej: Pergamino, Buenos Aires / Balcarce / Río Cuarto / Bandera...",
            label_visibility="collapsed"
        )
        submit_search = col_s_btn.form_submit_button("📍 Buscar Zona", use_container_width=True)

    if submit_search:
        if query_input and query_input.strip():
            with st.spinner(f"Consultando IGN Georef para '{query_input.strip()}'..."):
                geo_res = search_location_argentina(query_input.strip())
                if geo_res.get("ok"):
                    st.session_state.map_center = [geo_res["lat"], geo_res["lon"]]
                    st.session_state.map_zoom = geo_res.get("zoom_sugerido", 12)
                    st.session_state.fit_bounds_target = geo_res.get("folium_bounds")
                    st.session_state.map_version += 1
                    st.session_state.last_searched_location = geo_res
                    st.rerun()
                else:
                    st.error(geo_res.get("error", f"No se encontró la ubicación '{query_input}'."))
        else:
            st.warning("⚠️ Ingresá el nombre de una localidad, paraje o departamento.")

    # Notificación visual de la última ubicación posicionada
    if st.session_state.get("last_searched_location"):
        last_loc = st.session_state.last_searched_location
        st.markdown(
            f"""
            <div style="background-color: #f0fdf4; border: 1px solid #bbf7d0; border-left: 4px solid #16a34a; padding: 4px 10px; border-radius: 4px; margin-bottom: 8px; font-size: 0.83rem; color: #1e293b;">
                📍 <b>Visor posicionado en:</b> <span style="font-weight: 600; color: #15803d;">{last_loc.get('texto_formateado')}</span> 
                <span style="color: #64748b; font-size: 0.76rem;">({last_loc.get('fuente')})</span>
            </div>
            """,
            unsafe_allow_html=True
        )

    # Controles de Encuadre, Limpieza y Reset del Visor
    col_zoom1, col_zoom2, col_zoom3 = st.columns([1.2, 1.2, 1.0])
    btn_fit_area = col_zoom1.button("🎯 Centrar Área", use_container_width=True, help="Encuadra el visor en el área seleccionada o el ráster clasificado")
    btn_clear_map = col_zoom2.button("🗑️ Limpiar Visor", use_container_width=True, help="Borra la selección rectangular, la clasificación y el drenaje")
    btn_reset_mar = col_zoom3.button("🌊 Reset: Inicio", use_container_width=True, help="Restaura la vista inicial en Laguna Mar Chiquita (Córdoba)")

    if btn_fit_area:
        st.session_state.map_version += 1
        if st.session_state.classification_result and st.session_state.classification_result.get("folium_bounds"):
            target_b = st.session_state.classification_result["folium_bounds"]
        elif st.session_state.drainage_result and st.session_state.drainage_result.get("folium_bounds"):
            target_b = st.session_state.drainage_result["folium_bounds"]
        elif st.session_state.current_bbox:
            bbox = st.session_state.current_bbox
            target_b = [[bbox[1], bbox[0]], [bbox[3], bbox[2]]]
        else:
            target_b = [[DEFAULT_BBOX[1], DEFAULT_BBOX[0]], [DEFAULT_BBOX[3], DEFAULT_BBOX[2]]]
        st.session_state.fit_bounds_target = target_b
        st.session_state.map_center = [
            round((target_b[0][0] + target_b[1][0]) / 2.0, 5),
            round((target_b[0][1] + target_b[1][1]) / 2.0, 5)
        ]
        st.rerun()

    if btn_clear_map:
        # Borra el área seleccionada, el ráster clasificado y las líneas de drenaje
        st.session_state.map_version += 1
        st.session_state.drawn_geometry = None
        st.session_state.classification_result = None
        _clear_landcover_comparison()
        st.session_state.drainage_result = None
        st.session_state.fit_bounds_target = None
        st.rerun()

    if btn_reset_mar:
        st.session_state.map_version += 1
        st.session_state.map_center = MAR_CHIQUITA_CENTER
        st.session_state.map_zoom = MAR_CHIQUITA_ZOOM
        st.session_state.current_bbox = DEFAULT_BBOX
        st.session_state.drawn_geometry = None
        st.session_state.fit_bounds_target = None
        st.session_state.classification_result = None
        _clear_landcover_comparison()
        st.session_state.drainage_result = None
        st.session_state.last_searched_location = None
        st.rerun()


    # Crear mapa folium con capa base Google Híbrido (Satelital + Rutas/Límites/Ciudades)
    m = folium.Map(
        location=st.session_state.map_center,
        zoom_start=st.session_state.map_zoom,
        tiles=None,
        control_scale=True
    )
    folium.TileLayer(
        tiles="https://mt1.google.com/vt/lyrs=y&x={x}&y={y}&z={z}",
        attr="Google Hybrid",
        name="🗺️ Google Híbrido (Satelital + Rutas/Límites)",
        overlay=False,
        control=True
    ).add_to(m)

    # Etiqueta en la esquina inferior derecha situada por encima de la barra de Leaflet
    watermark_html = """
    <div style="
        position: absolute;
        bottom: 20px;
        right: 5px;
        z-index: 999;
        background-color: rgba(255, 255, 255, 0.88);
        padding: 2px 7px;
        border-radius: 3px;
        font-size: 10px;
        color: #334155;
        border: 1px solid #cbd5e1;
        box-shadow: 0 1px 2px rgba(0,0,0,0.15);
        pointer-events: none;
        font-family: sans-serif;
    ">
        🛰️ <b>Base:</b> Google Hybrid <i>(Mosaico Compuesto)</i>
    </div>
    """
    m.get_root().html.add_child(folium.Element(watermark_html))

    # Si se solicitó centrar y maximizar el área clasificada / AOI
    if st.session_state.fit_bounds_target:
        m.fit_bounds(st.session_state.fit_bounds_target)

    # Renderizar el área delimitada activa únicamente si hay una geometría activa
    if st.session_state.drawn_geometry:
        folium.GeoJson(
            st.session_state.drawn_geometry,
            name="📍 Área Delimitada",
            style_function=lambda x: {
                "color": "#e53935",
                "weight": 2.5,
                "fillColor": "#e53935",
                "fillOpacity": 0.15,
                "dashArray": "5, 5"
            },
            tooltip="Área activa para el análisis"
        ).add_to(m)

    current_selection_context = _landcover_selection_context(
        st.session_state.current_bbox,
        st.session_state.drawn_geometry
    )

    # Si hay una clasificación previa con overlay generado, superponerla en el mapa
    if st.session_state.classification_result:
        res_prev = st.session_state.classification_result
        overlay_path = res_prev.get("overlay_generado")
        f_bounds = res_prev.get("folium_bounds")
        
        # Etiqueta clara con método y fecha/año para evitar cualquier confusión
        modelo_str = str(res_prev.get("modelo", ""))
        is_ia = any(k in modelo_str for k in ("WorldCover", "LULC", "Deep Learning", "IA"))
        if is_ia:
            year_tag = res_prev.get("año_referencia") or "2021"
            src_short = "Esri LULC" if "Esri" in modelo_str or "LULC" in modelo_str else "WorldCover"
            overlay_name = f"🛰️ Cobertura [IA - {src_short} {year_tag}]"
        else:
            fecha_tag = res_prev.get("fecha_analizada") or "S2"
            overlay_name = f"🛰️ Cobertura [Radiometría - S2 {fecha_tag}]"
        
        if overlay_path and os.path.exists(overlay_path) and f_bounds:
            ImageOverlay(
                name=overlay_name,
                image=overlay_path,
                bounds=f_bounds,
                opacity=0.75,
                interactive=True,
                cross_origin=False,
                zindex=10
            ).add_to(m)

        urban_overlay_path = res_prev.get("urban_overlay_generado")
        if (
            st.session_state.get("show_urbanization_overlay", False)
            and urban_overlay_path
            and os.path.exists(urban_overlay_path)
            and f_bounds
        ):
            ImageOverlay(
                name="🏙️ Urbanización [Rojo: construido / Verde: no construido]",
                image=urban_overlay_path,
                bounds=f_bounds,
                opacity=0.8,
                interactive=True,
                cross_origin=False,
                zindex=15
            ).add_to(m)

    temporal_overlay = st.session_state.get("urban_temporal_comparison")
    if (
        st.session_state.get("show_urban_change_overlay", False)
        and temporal_overlay
        and temporal_overlay.get("context") == current_selection_context
    ):
        change = temporal_overlay["change"]
        if os.path.exists(change["overlay_generado"]):
            ImageOverlay(
                name=(
                    f"🏙️ Cambio Esri {change['año_inicial']}–{change['año_final']} "
                    "[Naranja: nuevo / Azul: perdido]"
                ),
                image=change["overlay_generado"],
                bounds=change["folium_bounds"],
                opacity=0.85,
                interactive=True,
                cross_origin=False,
                zindex=16
            ).add_to(m)

    # Si hay análisis de red de drenaje con overlay generado, superponerlo en el mapa
    if st.session_state.get("drainage_result"):
        res_drain = st.session_state.drainage_result
        d_overlay_path = res_drain.get("overlay_generado")
        d_bounds = res_drain.get("folium_bounds")
        if d_overlay_path and os.path.exists(d_overlay_path) and d_bounds:
            ImageOverlay(
                name="🌊 Red de Drenaje Hídrico (Dirección + Pendiente)",
                image=d_overlay_path,
                bounds=d_bounds,
                opacity=0.88,
                interactive=True,
                cross_origin=False,
                zindex=20
            ).add_to(m)

    # Herramienta de dibujo con soporte de edición y borrado (papelera)
    draw = Draw(
        export=True,
        filename="area_seleccionada.geojson",
        position="topleft",
        draw_options={
            "polyline": False,
            "circle": False,
            "circlemarker": False,
            "marker": False,
            "polygon": True,
            "rectangle": True
        },
        edit_options={
            "edit": True,
            "remove": True
        }
    )
    draw.add_to(m)
    folium.LayerControl(position="topright", collapsed=True).add_to(m)

    # Configurar returned_objects=['last_active_drawing', 'all_drawings'] y key dinámica
    map_output = st_folium(
        m, 
        width="100%", 
        height=420, 
        returned_objects=["last_active_drawing", "all_drawings"],
        key=f"main_map_{st.session_state.map_version}"
    )

    # Procesar eventos del mapa: dibujo nuevo o borrado con la papelera
    if map_output:
        all_drawings = map_output.get("all_drawings")
        last_drawing = map_output.get("last_active_drawing")

        # CASO A: El usuario hizo clic en la papelera y eliminó los dibujos en el mapa
        if all_drawings is not None and len(all_drawings) == 0 and (
            st.session_state.drawn_geometry is not None
            or st.session_state.classification_result is not None
            or st.session_state.landcover_comparison_results
            or st.session_state.drainage_result is not None
        ):
            st.session_state.drawn_geometry = None
            st.session_state.classification_result = None
            _clear_landcover_comparison()
            st.session_state.drainage_result = None
            st.session_state.fit_bounds_target = None
            st.session_state.map_version += 1
            st.rerun()

        # CASO B: El usuario realizó un nuevo dibujo de área
        elif last_drawing and last_drawing.get("geometry"):
            geom = last_drawing.get("geometry")
            try:
                poly = shape(geom)
                minx, miny, maxx, maxy = poly.bounds
                new_bbox = [minx, miny, maxx, maxy]
                if new_bbox != st.session_state.current_bbox or geom != st.session_state.drawn_geometry:
                    st.session_state.current_bbox = new_bbox
                    st.session_state.drawn_geometry = geom
                    delta_deg = max(maxx - minx, maxy - miny)
                    st.session_state.map_center = [
                        round((miny + maxy) / 2.0, 5),
                        round((minx + maxx) / 2.0, 5)
                    ]
                    if delta_deg > 0:
                        st.session_state.map_zoom = max(8, min(15, round(math.log2(360.0 / delta_deg) - 1)))
                    # Limpiar clasificación previa y encuadre forzado para que el visor no salte a la posición anterior
                    st.session_state.classification_result = None
                    _clear_landcover_comparison()
                    st.session_state.drainage_result = None
                    st.session_state.fit_bounds_target = None
            except Exception as e:
                st.warning(f"Error procesando geometría: {e}")

    # Consultar ubicación administrativa oficial y métricas si hay geometría activa
    has_selection = st.session_state.drawn_geometry is not None
    if has_selection:
        admin_info = cached_admin_location(tuple(st.session_state.current_bbox))
        loc_text = admin_info.get("texto_formateado", "Argentina")
        fuente_text = admin_info.get("fuente", "IGN Georef")

        # Estimación en tiempo real de dimensiones, cantidad de píxeles (10m) y superficie
        dim_info = estimate_bbox_dimensions(st.session_state.current_bbox)
        px_total_str = f"{dim_info['total_pixeles']:,}"
        ha_total_str = f"{dim_info['superficie_ha']:,.1f}"
        km2_total_str = f"{dim_info['superficie_km2']:,.1f}"
        grid_dim_str = f"{dim_info['pixeles_ancho']:,} x {dim_info['pixeles_alto']:,} px"

        # Estilos dinámicos según nivel de carga computacional
        badge_bg = "#f0fdf4" if dim_info["nivel"] == "optimo" else ("#fffbeb" if dim_info["nivel"] == "advertencia" else "#fef2f2")
        badge_border = "#bbf7d0" if dim_info["nivel"] == "optimo" else ("#fde68a" if dim_info["nivel"] == "advertencia" else "#fecaca")
        badge_left = "#16a34a" if dim_info["nivel"] == "optimo" else ("#d97706" if dim_info["nivel"] == "advertencia" else "#dc2626")

        st.markdown(
            f"""
            <div style="background-color: {badge_bg}; border: 1px solid {badge_border}; border-left: 4px solid {badge_left}; padding: 8px 12px; border-radius: 6px; margin-top: 6px; margin-bottom: 8px; font-size: 0.88rem; color: #1e293b;">
                📍 <b>Rectángulo que rodea la selección (BBox):</b> <code>[Lon: {st.session_state.current_bbox[0]} a {st.session_state.current_bbox[2]}, Lat: {st.session_state.current_bbox[1]} a {st.session_state.current_bbox[3]}]</code><br>
                🏛️ <b>Ubicación:</b> <span style="font-weight: 600; color: #15803d;">{loc_text}</span> &nbsp;<span style="color: #64748b; font-size: 0.78rem;">({fuente_text})</span><br>
                📐 <b>Estimación del rectángulo con píxeles de 10 m:</b> <b>{px_total_str} píxeles</b> ({grid_dim_str}) &nbsp;|&nbsp; <b>{ha_total_str} ha</b> (~{km2_total_str} km²)
            </div>
            """,
            unsafe_allow_html=True
        )
        st.caption(
            "El BBox es el rectángulo que rodea la forma dibujada; “10 m” indica el tamaño aproximado de cada "
            "píxel de referencia, no el tamaño de la selección. En polígonos, el BBox puede incluir terreno de "
            "afuera y se usa para estimar la consulta y su límite de seguridad; las estadísticas y los rásteres "
            "se recortan al contorno. El DEM tiene resolución de 30 m."
        )

        if dim_info["bloqueado"]:
            st.error(dim_info["mensaje"])
        elif dim_info["nivel"] == "advertencia":
            st.warning(dim_info["mensaje"])
        
        can_classify = not dim_info["bloqueado"]

        if can_classify:
            col_cfg_btn, col_drain_btn = st.columns([1.1, 1.3])
            if col_cfg_btn.button("⚙️ Clasificar Coberturas", type="primary", use_container_width=True):
                dialog_clasificacion()

            if col_drain_btn.button("🌊 Red de Drenaje y Pendientes", use_container_width=True, help="Descarga Copernicus DEM 30m y calcula líneas de escurrimiento con dirección e intensidad por pendiente"):
                with st.spinner("Descargando Copernicus DEM 30m y modelando red de drenaje superficial..."):
                    try:
                        d_res = analyze_drainage_and_slope(
                            bbox=st.session_state.current_bbox,
                            classification_context=st.session_state.classification_result,
                            selection_geometry=st.session_state.drawn_geometry
                        )
                        st.session_state.drainage_result = d_res
                        st.session_state.map_version += 1
                        if d_res.get("folium_bounds"):
                            st.session_state.fit_bounds_target = d_res["folium_bounds"]
                        st.rerun()
                    except Exception as e:
                        st.error(f"Error al calcular drenaje hídrico: {e}")

    else:
        st.markdown(
            """
            <div style="background-color: #f8fafc; border: 1px solid #e2e8f0; border-left: 4px solid #64748b; padding: 8px 12px; border-radius: 6px; margin-top: 6px; margin-bottom: 8px; font-size: 0.88rem; color: #475569;">
                📍 <b>Estado del Visor:</b> <i>Sin área seleccionada. Trazá un rectángulo o un polígono sobre el mapa satelital para definir tu área de análisis.</i>
            </div>
            """,
            unsafe_allow_html=True
        )
        can_classify = False

    st.markdown("---")

    # =========================================================
    # SECCIÓN 2: RESULTADOS, COBERTURAS E HIDROLOGÍA
    # =========================================================
    st.subheader("2. 📊 Resultados, Coberturas, Urbanización e Hidrología")

    has_class_res = st.session_state.classification_result is not None
    result_for_tabs = st.session_state.classification_result or {}
    has_urban_res = result_for_tabs.get("coleccion_stac") in {
        "esa-worldcover",
        "io-lulc-annual-v02",
    }
    has_drain_res = st.session_state.get("drainage_result") is not None

    result_sections = []
    if has_class_res:
        result_sections.append(("coberturas", "🛰️ Coberturas del Suelo"))
    if has_urban_res:
        result_sections.append(("urbanizacion", "🏙️ Urbanización"))
    if has_drain_res:
        result_sections.append(("hidrologia", "🌊 Hidrología y Red de Drenaje"))

    if len(result_sections) > 1:
        section_tabs = st.tabs([label for _, label in result_sections])
        section_containers = {
            key: container for (key, _), container in zip(result_sections, section_tabs)
        }
    elif result_sections:
        section_containers = {result_sections[0][0]: st.container()}
    else:
        section_containers = {}

    tab_cob = section_containers.get("coberturas")
    tab_urban = section_containers.get("urbanizacion")
    tab_drain = section_containers.get("hidrologia")

    comparison_results = st.session_state.landcover_comparison_results
    esa_comparison_result = comparison_results.get("esa-worldcover")
    esri_comparison_result = comparison_results.get("io-lulc-annual-v02")
    comparison_visible = (
        esa_comparison_result is not None
        and esri_comparison_result is not None
        and str(esa_comparison_result.get("año_referencia"))
        == str(esri_comparison_result.get("año_referencia"))
    )

    # ---------------------------------------------------------
    # TAB / SECCIÓN A: COBERTURAS DEL SUELO
    # ---------------------------------------------------------
    if tab_cob is not None:
        with tab_cob:
            res = st.session_state.classification_result
            col_hdr_1, col_hdr_2 = st.columns([1.5, 1.0])
            fecha_display = res.get("fecha_analizada") or res.get("año_referencia") or "N/A"
            col_hdr_1.markdown(f"#### 🛰️ Coberturas | 📅 `{fecha_display}` ({res.get('modelo')})")
            if col_hdr_2.button("🔄 Cambiar Método / Fecha", use_container_width=True):
                dialog_clasificacion()

            ub_res = res.get("ubicacion_administrativa") or cached_admin_location(tuple(st.session_state.current_bbox))
            if ub_res and ub_res.get("texto_formateado"):
                st.info(f"🏛️ **Jurisdicción Territorial:** {ub_res['texto_formateado']} *(Fuente: {ub_res.get('fuente', 'IGN Georef')})*")

            if comparison_visible:
                _render_landcover_comparison(esa_comparison_result, esri_comparison_result)
                st.divider()

            # Caso Modelo IA Multiclase (ESA WorldCover o Esri 10m Annual LULC)
            is_multiclass_result = any(
                k in str(res.get("modelo")) for k in ("WorldCover", "LULC", "Deep Learning")
            )
            if is_multiclass_result:
                if not comparison_visible:
                    min_cell_area = res.get("area_celda_min_m2")
                    max_cell_area = res.get("area_celda_max_m2")
                    if min_cell_area is not None and max_cell_area is not None:
                        if min_cell_area == max_cell_area:
                            cell_area_text = f"{min_cell_area:,.2f} m² por celda"
                        else:
                            cell_area_text = f"{min_cell_area:,.2f}–{max_cell_area:,.2f} m² por celda"
                        st.info(
                            f"📐 **Superficie y porcentajes calculados por área física:** {cell_area_text} "
                            f"(grilla {res.get('crs_raster', 'CRS desconocido')}). Aunque los mapas se describan "
                            "como de 10 m, las grillas pueden tener distinta área por celda; por eso los conteos "
                            "de píxeles no se comparan directamente entre fuentes."
                        )

                    coberturas = res["coberturas"]
                    sorted_classes = sorted(coberturas.values(), key=lambda x: x["hectareas"], reverse=True)
                    top_classes = sorted_classes[:4]

                    cols = st.columns(len(top_classes))
                    for i, c in enumerate(top_classes):
                        cols[i].metric(
                            c["nombre"].split("(")[0].strip(),
                            f"{c['porcentaje']}%",
                            f"{c['hectareas']:,.1f} ha"
                        )

                    with st.expander("📋 Ver desglose completo de todas las clases taxonómicas"):
                        table_data = []
                        for c in sorted_classes:
                            table_data.append({
                                "Código": c["codigo"],
                                "Tipo de Cobertura": c["nombre"],
                                "Porcentaje (%)": f"{c['porcentaje']}%",
                                "Superficie (ha)": f"{c['hectareas']:,.1f}",
                                "Celdas del ráster": f"{c['pixeles']:,}"
                            })
                        st.table(table_data)

            # Caso Sentinel-2 NDVI (3 Clases)
            else:
                m_col1, m_col2, m_col3, m_col4 = st.columns(4)
                veg = res["coberturas"]["vegetacion"]
                suelo = res["coberturas"]["suelo_desnudo"]
                agua = res["coberturas"].get("cuerpos_de_agua", {"porcentaje": 0.0, "hectareas": 0.0})
                
                m_col1.metric("🌿 Vegetación", f"{veg['porcentaje']}%", f"{veg['hectareas']:,.1f} ha")
                m_col2.metric("🏜️ Suelo Desnudo", f"{suelo['porcentaje']}%", f"{suelo['hectareas']:,.1f} ha")
                m_col3.metric("💧 Agua", f"{agua['porcentaje']}%", f"{agua['hectareas']:,.1f} ha")
                m_col4.metric("📐 Superficie Total", f"{res['superficie_total_ha']:,.1f} ha")

            mapa_path = res.get("mapa_generado")
            if mapa_path and os.path.exists(mapa_path) and not (is_multiclass_result and comparison_visible):
                st.image(mapa_path, caption=f"Detalle Temático de Clasificación | Fecha/Año: {fecha_display}", use_container_width=True)

    # ---------------------------------------------------------
    # TAB / SECCIÓN B: URBANIZACIÓN Y EXPANSIÓN
    # ---------------------------------------------------------
    if tab_urban is not None:
        with tab_urban:
            _render_urbanization_analysis(
                result_for_tabs,
                st.session_state.current_bbox,
                st.session_state.drawn_geometry,
                comparison_results if comparison_visible else None
            )

    # ---------------------------------------------------------
    # TAB / SECCIÓN C: HIDROLOGÍA Y RED DE DRENAJE
    # ---------------------------------------------------------
    if tab_drain is not None:
        with tab_drain:
            d_res = st.session_state.drainage_result
            col_dh1, col_dh2 = st.columns([1.5, 1.0])
            col_dh1.markdown("#### 🌊 Red de Drenaje y Pendientes (Copernicus DEM 30m)")
            if col_dh2.button("🔄 Recalcular Drenaje", use_container_width=True):
                with st.spinner("Recalculando modelo de drenaje superficial..."):
                    try:
                        d_res = analyze_drainage_and_slope(
                            bbox=st.session_state.current_bbox,
                            classification_context=st.session_state.classification_result
                        )
                        st.session_state.drainage_result = d_res
                        st.session_state.map_version += 1
                        st.rerun()
                    except Exception as e:
                        st.error(f"Error: {e}")

            # Métricas Topográficas Principales
            dc1, dc2, dc3, dc4 = st.columns(4)
            dc1.metric("⛰️ Desnivel", f"{d_res['elevacion']['desnivel_m']} m", f"Cotas: {d_res['elevacion']['minima_msnm']} a {d_res['elevacion']['maxima_msnm']} m")
            dc2.metric("📐 Pendiente Media", f"{d_res['pendientes']['media_pct']}%", f"Máx: {d_res['pendientes']['maxima_pct']}%")
            dc3.metric("🧭 Rumbo de Flujo", f"{d_res['direccion_flujo']['rumbo_cardinal']}", f"Acimut: {d_res['direccion_flujo']['acimut_grados']}°")
            dc4.metric("📐 Superficie", f"{d_res['superficie_total_ha']:,.1f} ha", "Copernicus 30m")

            # Diagnóstico Agrohidrológico y Recomendación
            if d_res.get("analisis_agrohidrologico") and d_res["analisis_agrohidrologico"].get("riesgo_erosion_hidrica"):
                agro = d_res["analisis_agrohidrologico"]
                st.markdown(
                    f"""
                    <div style="background-color: #eff6ff; border: 1px solid #bfdbfe; border-left: 4px solid #2563eb; padding: 8px 12px; border-radius: 6px; margin-top: 6px; margin-bottom: 10px; font-size: 0.88rem; color: #1e3a8a;">
                        🌊 <b>Evaluación de Riesgo de Erosión Hídrica:</b> <b>{agro.get('riesgo_erosion_hidrica')}</b><br>
                        💡 <b>Recomendación de Manejo:</b> {agro.get('recomendacion_conservacion')}
                    </div>
                    """,
                    unsafe_allow_html=True
                )

            with st.expander("📋 Ver distribución cuantitativa por rangos de pendiente"):
                dist = d_res["pendientes"]["distribucion"]
                table_dist = []
                for k, v in dist.items():
                    table_dist.append({
                        "Rango de Pendiente": v["nombre"],
                        "Dinámica / Escurrimiento": v["descripcion"],
                        "Superficie (ha)": f"{v['hectareas']:,.1f}",
                        "Porcentaje (%)": f"{v['porcentaje']}%"
                    })
                st.table(table_dist)

            d_mapa_path = d_res.get("mapa_generado")
            if d_mapa_path and os.path.exists(d_mapa_path):
                st.image(d_mapa_path, caption="Topografía 3D, Líneas de Drenaje Hídrico y Zonificación de Pendientes", use_container_width=True)

    if not has_class_res and not has_drain_res:
        if has_selection and can_classify:
            st.info("💡 **Área delimitada lista.** Presioná **'⚙️ Clasificar Coberturas'** para identificar coberturas y habilitar el análisis de urbanización, o **'🌊 Red de Drenaje y Pendientes'** para modelar el escurrimiento hídrico.")
        else:
            st.info("📍 Trazá un rectángulo o un polígono sobre el mapa satelital para habilitar la clasificación de coberturas y la red de drenaje.")

# -------------------------------------------------------------
# COLUMNA DERECHA: ASISTENTE (CONSULTAS Y RAG)
# -------------------------------------------------------------
with col_right:
    st.subheader("3. 🤖 Asistente (Consultas y RAG)")
    
    # Verificar si el cliente LLM está conectado y mostrar badge informativo + acceso directo
    agent_inst = st.session_state.agent
    if agent_inst.client is None:
        agent_inst.client = agent_inst._init_client()
        
    llm_col_status, llm_col_cfg = st.columns([2.4, 1.2])
    with llm_col_status:
        if getattr(agent_inst, "last_error", None):
            st.caption("🟠 **Fallback Automático Activo:** Cuota de API agotada → Respondiendo con Motor Local")
        elif agent_inst.client is not None:
            st.caption(f"🟢 **LLM Conectado:** `{agent_inst.model}` (Inferencia Activa)")
        else:
            st.caption("🟡 **Modo Local:** Motor de Contingencia (Sin API Key / Fallback)")
    with llm_col_cfg:
        with st.popover("🔌 Enlace LLM / Seg.", use_container_width=True):
            st.markdown("**🤖 Estado del Modelo LLM**")
            st.caption(f"Modelo activo: `{agent_inst.model}`")
            st.caption("Podés cambiar el proveedor (`Groq`, `HuggingFace`, `OpenAI`) o la API Key en el panel **⚙️ Configuración del Sistema** de la barra lateral izquierda.")
            if st.button("🛡️ Abrir Auditoría Harness & Seguridad", key="btn_audit_inline", use_container_width=True):
                dialog_harness_seguridad()

    q_col1, q_col2, q_col3, q_col4 = st.columns([1.05, 1.25, 1.05, 1.25])
    preset_query = None
    if q_col1.button("📉 Coberturas", use_container_width=True):
        preset_query = "Analizá y diagnosticá la distribución cuantitativa de coberturas obtenidas por el modelo en el área seleccionada, indicando superficies en hectáreas, porcentajes y su balance agroambiental."
    if q_col2.button("🌊 Drenaje y Pendiente", use_container_width=True):
        preset_query = "Analizá y diagnosticá la red de drenaje hídrico superficial, pendientes (%) y dirección de escurrimiento en el área seleccionada, indicando el riesgo de erosión hídrica en sectores productivos."
    if q_col3.button("🛠️ Stack y Código", use_container_width=True):
        preset_query = "Explicá el stack tecnológico utilizado para construir esta app, su arquitectura modular y cómo intervenir o modificar el código según la guía del proyecto."
    if q_col4.button("🛡️ Harness y Seguridad", use_container_width=True):
        preset_query = "Explicá cómo se integran el Agent Harness, la Ciberseguridad (Guardrails OWASP), el Sandbox y los Contenedores en la arquitectura de este proyecto."

    chat_container = st.container(height=450)
    with chat_container:
        if not st.session_state.chat_history:
            st.info("👋 Podés hacer consultas en lenguaje natural para que el asistente interprete los datos cuantitativos clasificados, evalúe la red de drenaje hídrico o explique la arquitectura, seguridad y código de la app.")

        for chat in st.session_state.chat_history:
            with st.chat_message(chat["role"]):
                st.markdown(chat["content"])

                # Mostrar píldora de telemetría (Tokens, Latencia, Pasos, Seguridad) bajo cada respuesta
                if chat.get("metrics"):
                    m_info = chat["metrics"]
                    st.markdown(
                        f"""
                        <div style="background-color: #f1f5f9; border: 1px solid #cbd5e1; border-radius: 5px; padding: 4px 10px; margin-top: 6px; margin-bottom: 4px; font-size: 0.76rem; color: #334155;">
                            ⏱️ <b>Latencia:</b> <code>{m_info.get('total_latency_ms', 0)} ms</code> <i>(LLM: {m_info.get('llm_latency_ms', 0)} ms | Tool: {m_info.get('tool_latency_ms', 0)} ms)</i> &nbsp;|&nbsp;
                            🪙 <b>Tokens:</b> <code>{m_info.get('total_tokens', 0):,}</code> <i>(Prompt: {m_info.get('prompt_tokens', 0):,} / Salida: {m_info.get('completion_tokens', 0):,})</i> &nbsp;|&nbsp;
                            🔄 <b>Pasos ReAct:</b> <code>{m_info.get('steps_used', 1)}/{m_info.get('max_steps', 7)}</code> &nbsp;|&nbsp;
                            🛡️ <b>Seguridad:</b> <code>{m_info.get('security_status', 'OK')}</code>
                        </div>
                        """,
                        unsafe_allow_html=True
                    )

                if chat.get("trace"):
                    with st.expander("🔍 Ver Traza de Razonamiento ReAct y Telemetría por Paso"):
                        for step in chat["trace"]:
                            lat_str = f" | ⏱️ Total: {step['latency_ms']} ms (LLM: {step.get('llm_latency_ms', 0)} ms, Tool: {step.get('tool_latency_ms', 0)} ms)" if step.get("latency_ms") is not None else ""
                            tok_str = f" | 🪙 Tokens: {step.get('total_tokens', 0)} (In: {step.get('prompt_tokens', 0)}, Out: {step.get('completion_tokens', 0)})" if step.get("total_tokens") else ""
                            st.markdown(f"**Paso {step['step']}:** `{step.get('action') or 'Respuesta Final'}`{lat_str}{tok_str}")
                            st.text(step["thought_and_output"])
                            if step.get("observation"):
                                st.caption("Observación:")
                                st.text(str(step["observation"])[:300])

    user_input = st.chat_input("Escribí tu consulta técnica...")
    query_to_run = preset_query or user_input

    if query_to_run:
        max_allowed_q = current_user.get("max_queries_session", 30)
        if st.session_state.user_queries_used >= max_allowed_q:
            st.warning(f"⛔ Alcanzaste el límite máximo de consultas permitido para tu clave en esta sesión ({max_allowed_q} consultas).")
        else:
            st.session_state.user_queries_used += 1
            admin_context = cached_admin_location(tuple(st.session_state.current_bbox)).get("texto_formateado", "Argentina")
            final_query = f"{query_to_run} [BBox activo: {st.session_state.current_bbox}] [Ubicación Administrativa: {admin_context}]"
            if st.session_state.drawn_geometry:
                geometry_context = json.dumps(
                    st.session_state.drawn_geometry,
                    ensure_ascii=False,
                    separators=(",", ":")
                )
                final_query += f" [Geometría activa GeoJSON: {geometry_context}]"
            if st.session_state.classification_result:
                final_query += f" [Última Clasificación: {json.dumps(st.session_state.classification_result)}]"
            if st.session_state.get("drainage_result"):
                final_query += f" [Último Análisis de Drenaje Hídrico: {json.dumps(st.session_state.drainage_result)}]"

            st.session_state.chat_history.append({"role": "user", "content": query_to_run})

            with st.spinner("🤖 El asistente está razonando e integrando evidencia..."):
                answer, trace = st.session_state.agent.run(final_query)
                run_metrics = getattr(st.session_state.agent, "last_run_metrics", {})

                st.session_state.chat_history.append({
                    "role": "assistant",
                    "content": answer,
                    "trace": trace,
                    "metrics": run_metrics
                })
                st.rerun()

