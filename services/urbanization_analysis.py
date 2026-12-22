"""Analysis helpers for built-up land-cover classes."""
import csv
import io
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import rasterio
from rasterio.crs import CRS
from rasterio.enums import Resampling
from rasterio.transform import array_bounds
from rasterio.warp import reproject, transform, transform_bounds

from services.raster_utils import area_hectares_for_mask, pixel_area_hectares_by_row

_MAX_URBAN_RUNS = 100_000


def _connected_patch_statistics(
    urban_mask: np.ndarray,
    row_areas_ha: np.ndarray,
    raster_transform: Any,
    raster_crs: Any,
    limit: int = 100
) -> Tuple[int, float, List[Dict[str, Any]]]:
    parent: List[int] = []
    rank: List[int] = []
    runs: List[Tuple[int, int, int, int]] = []
    previous_runs: List[Tuple[int, int, int]] = []

    def find(component: int) -> int:
        while parent[component] != component:
            parent[component] = parent[parent[component]]
            component = parent[component]
        return component

    def union(first: int, second: int) -> None:
        root_first = find(first)
        root_second = find(second)
        if root_first == root_second:
            return
        if rank[root_first] < rank[root_second]:
            root_first, root_second = root_second, root_first
        parent[root_second] = root_first
        if rank[root_first] == rank[root_second]:
            rank[root_first] += 1

    for row_index, row in enumerate(urban_mask):
        columns = np.flatnonzero(row)
        if columns.size == 0:
            previous_runs = []
            continue

        breaks = np.flatnonzero(np.diff(columns) > 1) + 1
        starts = np.split(columns, breaks)
        current_runs = []
        for group in starts:
            start = int(group[0])
            end = int(group[-1]) + 1
            component = len(parent)
            parent.append(component)
            rank.append(0)

            for previous_start, previous_end, previous_component in previous_runs:
                if previous_start <= end and previous_end >= start:
                    union(component, previous_component)

            current_runs.append((start, end, component))
            runs.append((component, row_index, start, end))
            if len(runs) > _MAX_URBAN_RUNS:
                return -1, 0.0, []
        previous_runs = current_runs

    patches: Dict[int, Dict[str, float]] = {}
    for component, row_index, start, end in runs:
        root = find(component)
        pixel_count = end - start
        patch = patches.setdefault(root, {
            "pixeles": 0.0,
            "hectareas": 0.0,
            "suma_columna": 0.0,
            "suma_fila": 0.0,
        })
        patch["pixeles"] += pixel_count
        patch["hectareas"] += pixel_count * float(row_areas_ha[row_index])
        patch["suma_columna"] += pixel_count * (start + end) / 2.0
        patch["suma_fila"] += pixel_count * (row_index + 0.5)

    ordered = sorted(patches.values(), key=lambda patch: patch["hectareas"], reverse=True)
    top_patches = []
    raster_crs = CRS.from_user_input(raster_crs)
    for index, patch in enumerate(ordered[:limit], start=1):
        pixel_count = int(patch["pixeles"])
        column = patch["suma_columna"] / pixel_count
        row = patch["suma_fila"] / pixel_count
        x, y = raster_transform @ (column, row)
        if raster_crs.is_geographic:
            longitude, latitude = x, y
        else:
            longitude, latitude = transform(raster_crs, "EPSG:4326", [x], [y])
            longitude, latitude = longitude[0], latitude[0]
        top_patches.append({
            "mancha": index,
            "hectareas": round(patch["hectareas"], 2),
            "pixeles": pixel_count,
            "centroide_longitud": round(float(longitude), 6),
            "centroide_latitud": round(float(latitude), 6),
        })

    return len(ordered), ordered[0]["hectareas"] if ordered else 0.0, top_patches


def analyze_urbanization_raster(
    data: np.ndarray,
    valid_mask: np.ndarray,
    built_up_code: int,
    row_areas_ha: np.ndarray,
    raster_transform: Any,
    raster_crs: Any,
    grid_size: int = 4,
    patch_limit: int = 100
) -> Dict[str, Any]:
    if data.ndim != 2 or valid_mask.shape != data.shape:
        raise ValueError("El ráster y la máscara válida deben compartir una grilla bidimensional.")
    if row_areas_ha.shape != (data.shape[0],):
        raise ValueError("Las áreas físicas deben contener un valor por fila del ráster.")
    if grid_size <= 0:
        raise ValueError("El tamaño de la cuadrícula debe ser positivo.")

    urban_mask = valid_mask & (data == built_up_code)
    valid_area_ha = area_hectares_for_mask(valid_mask, row_areas_ha)
    urban_area_ha = area_hectares_for_mask(urban_mask, row_areas_ha)
    non_urban_area_ha = max(0.0, valid_area_ha - urban_area_ha)
    patch_count, largest_patch_ha, patches = _connected_patch_statistics(
        urban_mask,
        row_areas_ha,
        raster_transform,
        raster_crs,
        limit=patch_limit
    )
    patch_note = None
    if patch_count < 0:
        patch_count = None
        largest_patch_ha = None
        patch_note = (
            "Se omitió el conteo de manchas conectadas porque la máscara supera el límite seguro "
            "de fragmentos; las superficies totales y la cuadrícula siguen disponibles."
        )

    height, width = data.shape
    sectors = []
    for grid_row in range(grid_size):
        row_start = grid_row * height // grid_size
        row_end = (grid_row + 1) * height // grid_size
        if row_start == row_end:
            continue
        for grid_column in range(grid_size):
            column_start = grid_column * width // grid_size
            column_end = (grid_column + 1) * width // grid_size
            if column_start == column_end:
                continue
            sector_valid = valid_mask[row_start:row_end, column_start:column_end]
            if not np.any(sector_valid):
                continue
            sector_urban = urban_mask[row_start:row_end, column_start:column_end]
            sector_areas = row_areas_ha[row_start:row_end]
            sector_area_ha = area_hectares_for_mask(sector_valid, sector_areas)
            sector_urban_ha = area_hectares_for_mask(sector_urban, sector_areas)
            sectors.append({
                "sector": f"F{grid_row + 1}-C{grid_column + 1}",
                "fila": grid_row + 1,
                "columna": grid_column + 1,
                "superficie_ha": round(sector_area_ha, 2),
                "construida_ha": round(sector_urban_ha, 2),
                "no_construida_ha": round(max(0.0, sector_area_ha - sector_urban_ha), 2),
                "porcentaje_construido": round(
                    (sector_urban_ha / sector_area_ha) * 100 if sector_area_ha else 0.0,
                    2
                ),
                "celdas_construidas": int(np.count_nonzero(sector_urban)),
            })

    built_up_percentage = urban_area_ha / valid_area_ha * 100 if valid_area_ha else 0.0
    return {
        "superficie_analizada_ha": round(valid_area_ha, 2),
        "construida_ha": round(urban_area_ha, 2),
        "no_construida_ha": round(non_urban_area_ha, 2),
        "porcentaje_construido": round(built_up_percentage, 2),
        "porcentaje_no_construido": round(max(0.0, 100 - built_up_percentage), 2),
        "celdas_construidas": int(np.count_nonzero(urban_mask)),
        "manchas_conectadas": patch_count,
        "mancha_mayor_ha": round(largest_patch_ha, 2) if largest_patch_ha is not None else None,
        "manchas": patches,
        "nota_manchas": patch_note,
        "cuadricula": {
            "filas": grid_size,
            "columnas": grid_size,
            "sectores": sectors,
        },
        "nota_cuadricula": (
            f"Cuadrícula relativa de {grid_size} × {grid_size} sobre la extensión del ráster; "
            "no representa manzanas ni límites administrativos."
        ),
    }


def _read_aligned_urban_masks(
    reference_mask_path: str,
    comparison_mask_path: str
) -> Tuple[np.ndarray, np.ndarray, Any, Any, Dict[str, Any]]:
    with rasterio.open(reference_mask_path) as reference_src, rasterio.open(comparison_mask_path) as comparison_src:
        if reference_src.count != 1 or comparison_src.count != 1:
            raise ValueError("Cada máscara de urbanización debe contener una sola banda.")

        reference = reference_src.read(1)
        aligned_comparison = np.full(reference.shape, 255, dtype=np.uint8)
        reproject(
            source=comparison_src.read(1),
            destination=aligned_comparison,
            src_transform=comparison_src.transform,
            src_crs=comparison_src.crs,
            src_nodata=(
                comparison_src.nodata
                if comparison_src.nodata is not None
                else 255
            ),
            dst_transform=reference_src.transform,
            dst_crs=reference_src.crs,
            dst_nodata=255,
            resampling=Resampling.nearest
        )
        return (
            reference,
            aligned_comparison,
            reference_src.transform,
            reference_src.crs,
            reference_src.profile.copy(),
        )


def compare_urbanization_sources(
    esa_mask_path: str,
    esri_mask_path: str,
    output_raster_path: str
) -> Dict[str, Any]:
    """Compara las clases urbanas de ESA y Esri sobre la grilla de referencia ESA."""
    esa, esri, raster_transform, raster_crs, profile = _read_aligned_urban_masks(
        esa_mask_path,
        esri_mask_path
    )
    allowed_codes = np.array([0, 1, 255], dtype=np.uint8)
    if not np.isin(esa, allowed_codes).all() or not np.isin(esri, allowed_codes).all():
        raise ValueError("Las máscaras solo pueden contener 0, 1 o 255 como NoData.")

    common_valid = (esa != 255) & (esri != 255)
    if not np.any(common_valid):
        raise ValueError("Las fuentes no comparten píxeles válidos para comparar.")

    both_non_urban = common_valid & (esa == 0) & (esri == 0)
    both_urban = common_valid & (esa == 1) & (esri == 1)
    esa_only = common_valid & (esa == 1) & (esri == 0)
    esri_only = common_valid & (esa == 0) & (esri == 1)
    row_areas_ha = pixel_area_hectares_by_row(raster_transform, raster_crs, esa.shape[0])
    common_area_ha = area_hectares_for_mask(common_valid, row_areas_ha)

    categories = {
        "ambas_no_construido": both_non_urban,
        "ambas_construido": both_urban,
        "solo_esa": esa_only,
        "solo_esri": esri_only,
    }
    areas = {
        name: area_hectares_for_mask(mask, row_areas_ha)
        for name, mask in categories.items()
    }
    percentages = {
        name: area / common_area_ha * 100 if common_area_ha else 0.0
        for name, area in areas.items()
    }

    comparison = np.full(esa.shape, 255, dtype=np.uint8)
    comparison[both_non_urban] = 0
    comparison[both_urban] = 1
    comparison[esa_only] = 2
    comparison[esri_only] = 3

    output_path = Path(output_raster_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    profile.update(dtype="uint8", count=1, nodata=255, compress="deflate")
    with rasterio.open(output_path, "w", **profile) as output:
        output.write(comparison, 1)

    rgba = np.zeros((*comparison.shape, 4), dtype=np.uint8)
    rgba[both_non_urban] = [175, 205, 175, 100]
    rgba[both_urban] = [35, 115, 70, 220]
    rgba[esa_only] = [235, 130, 30, 230]
    rgba[esri_only] = [35, 115, 220, 230]
    overlay_path = output_path.with_suffix(".png")
    from PIL import Image

    Image.fromarray(rgba, mode="RGBA").save(overlay_path)

    bounds = array_bounds(comparison.shape[0], comparison.shape[1], raster_transform)
    geographic_bounds = transform_bounds(raster_crs, "EPSG:4326", *bounds)
    return {
        "superficie_comun_ha": round(common_area_ha, 2),
        "ambas_no_construido_ha": round(areas["ambas_no_construido"], 2),
        "ambas_construido_ha": round(areas["ambas_construido"], 2),
        "solo_esa_ha": round(areas["solo_esa"], 2),
        "solo_esri_ha": round(areas["solo_esri"], 2),
        "ambas_no_construido_pct": round(percentages["ambas_no_construido"], 2),
        "ambas_construido_pct": round(percentages["ambas_construido"], 2),
        "solo_esa_pct": round(percentages["solo_esa"], 2),
        "solo_esri_pct": round(percentages["solo_esri"], 2),
        "celdas_comunes": int(np.count_nonzero(common_valid)),
        "overlay_generado": str(overlay_path),
        "mapa_generado": str(output_path),
        "folium_bounds": [
            [geographic_bounds[1], geographic_bounds[0]],
            [geographic_bounds[3], geographic_bounds[2]],
        ],
    }


def compare_urbanization_masks(
    earlier_mask_path: str,
    later_mask_path: str,
    earlier_year: str,
    later_year: str,
    output_raster_path: str
) -> Dict[str, Any]:
    earlier, aligned_later, earlier_transform, earlier_crs, profile = _read_aligned_urban_masks(
        earlier_mask_path,
        later_mask_path
    )

    common_valid = (earlier != 255) & (aligned_later != 255)
    if not np.any(common_valid):
        raise ValueError("Los años elegidos no comparten píxeles válidos para comparar.")

    new_urban = common_valid & (earlier == 0) & (aligned_later == 1)
    lost_urban = common_valid & (earlier == 1) & (aligned_later == 0)
    earlier_urban = common_valid & (earlier == 1)
    later_urban = common_valid & (aligned_later == 1)
    row_areas_ha = pixel_area_hectares_by_row(earlier_transform, earlier_crs, earlier.shape[0])
    common_area_ha = area_hectares_for_mask(common_valid, row_areas_ha)
    new_area_ha = area_hectares_for_mask(new_urban, row_areas_ha)
    lost_area_ha = area_hectares_for_mask(lost_urban, row_areas_ha)
    earlier_area_ha = area_hectares_for_mask(earlier_urban, row_areas_ha)
    later_area_ha = area_hectares_for_mask(later_urban, row_areas_ha)

    change_codes = np.full(earlier.shape, 255, dtype=np.uint8)
    change_codes[common_valid] = 0
    change_codes[new_urban] = 1
    change_codes[lost_urban] = 2
    output_path = Path(output_raster_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    profile.update(dtype="uint8", count=1, nodata=255, compress="deflate")
    with rasterio.open(output_path, "w", **profile) as output:
        output.write(change_codes, 1)

    rgba = np.zeros((*change_codes.shape, 4), dtype=np.uint8)
    rgba[new_urban] = [235, 110, 30, 230]
    rgba[lost_urban] = [35, 115, 220, 230]
    overlay_path = output_path.with_suffix(".png")
    from PIL import Image

    Image.fromarray(rgba, mode="RGBA").save(overlay_path)

    bounds = array_bounds(change_codes.shape[0], change_codes.shape[1], earlier_transform)
    geographic_bounds = transform_bounds(earlier_crs, "EPSG:4326", *bounds)
    return {
        "año_inicial": str(earlier_year),
        "año_final": str(later_year),
        "superficie_comun_ha": round(common_area_ha, 2),
        "construida_inicial_ha": round(earlier_area_ha, 2),
        "construida_final_ha": round(later_area_ha, 2),
        "crecimiento_neto_ha": round(later_area_ha - earlier_area_ha, 2),
        "nueva_urbanizacion_ha": round(new_area_ha, 2),
        "urbanizacion_perdida_ha": round(lost_area_ha, 2),
        "nueva_urbanizacion_pct": round(new_area_ha / common_area_ha * 100, 2),
        "urbanizacion_perdida_pct": round(lost_area_ha / common_area_ha * 100, 2),
        "celdas_nuevas": int(np.count_nonzero(new_urban)),
        "celdas_perdidas": int(np.count_nonzero(lost_urban)),
        "overlay_generado": str(overlay_path),
        "mapa_generado": str(output_path),
        "folium_bounds": [
            [geographic_bounds[1], geographic_bounds[0]],
            [geographic_bounds[3], geographic_bounds[2]],
        ],
    }


def urbanization_results_csv(
    results_by_year: Dict[str, Dict[str, Any]],
    temporal_change: Optional[Dict[str, Any]] = None
) -> str:
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["tipo", "fuente", "año", "identificador", "superficie_ha", "porcentaje", "detalle"])

    for year in sorted(results_by_year):
        result = results_by_year[year]
        analysis = result["analisis_urbanizacion"]
        source = result.get("modelo", result.get("coleccion_stac", "N/A"))
        writer.writerow([
            "metadato", source, year, "superficie_analizada",
            analysis["superficie_analizada_ha"], "", ""
        ])
        writer.writerow([
            "resumen", source, year, "construida", analysis["construida_ha"],
            analysis["porcentaje_construido"], analysis["celdas_construidas"]
        ])
        writer.writerow([
            "resumen", source, year, "no_construida", analysis["no_construida_ha"],
            analysis["porcentaje_no_construido"], ""
        ])
        writer.writerow([
            "manchas", source, year, "cantidad_total", analysis["manchas_conectadas"],
            "", f"superficie_mayor={analysis['mancha_mayor_ha']} ha"
        ])
        for patch in analysis["manchas"]:
            writer.writerow([
                "mancha", source, year, patch["mancha"], patch["hectareas"], "",
                f"centroide={patch['centroide_longitud']},{patch['centroide_latitud']}; "
                f"celdas={patch['pixeles']}"
            ])
        for sector in analysis["cuadricula"]["sectores"]:
            writer.writerow([
                "cuadricula", source, year, sector["sector"], sector["construida_ha"],
                sector["porcentaje_construido"],
                f"superficie={sector['superficie_ha']} ha; "
                f"celdas_construidas={sector['celdas_construidas']}"
            ])

    if temporal_change:
        for metric in (
            "construida_inicial_ha",
            "construida_final_ha",
            "crecimiento_neto_ha",
            "nueva_urbanizacion_ha",
            "urbanizacion_perdida_ha",
            "nueva_urbanizacion_pct",
            "urbanizacion_perdida_pct",
        ):
            writer.writerow([
                "cambio_temporal",
                "Esri / Impact Observatory",
                f"{temporal_change['año_inicial']}-{temporal_change['año_final']}",
                metric,
                temporal_change[metric],
                "",
                f"superficie_comun={temporal_change['superficie_comun_ha']} ha"
            ])

    return output.getvalue()
