"""Utilidades compartidas para recortar y enmascarar rásteres."""
import math
from typing import Any, Dict, Optional, Tuple

import numpy as np
from rasterio.crs import CRS
from rasterio.enums import Resampling
from rasterio.features import geometry_mask
from rasterio.warp import reproject, transform_geom


SCL_EXCLUDED_CLASSES = frozenset({0, 1, 2, 3, 8, 9, 10, 11})


def pixel_area_hectares_by_row(transform: Any, crs: Any, height: int) -> np.ndarray:
    """Calcula el área física de cada celda por fila para grillas proyectadas o WGS84."""
    raster_crs = CRS.from_user_input(crs)
    if height <= 0:
        raise ValueError("La altura del ráster debe ser positiva para calcular el área de celda.")

    determinant = abs(transform.a * transform.e - transform.b * transform.d)
    if not np.isfinite(determinant) or determinant <= 0:
        raise ValueError("La transformación del ráster no define celdas con área positiva.")

    if raster_crs.is_projected:
        _, meters_per_unit = raster_crs.linear_units_factor
        area_ha = determinant * meters_per_unit**2 / 10_000
        return np.full(height, area_ha, dtype=np.float64)

    if raster_crs.is_geographic:
        if raster_crs.to_epsg() != 4326:
            raise ValueError("El cálculo de área para grillas geográficas solo admite EPSG:4326.")
        if not math.isclose(transform.b, 0.0) or not math.isclose(transform.d, 0.0):
            raise ValueError("El cálculo de área EPSG:4326 requiere una grilla sin rotación.")
        if transform.a == 0 or transform.e == 0:
            raise ValueError("La transformación del ráster no define celdas con ancho y alto positivos.")

        lat_edges = np.deg2rad(transform.f + np.arange(height + 1) * transform.e)
        lat_south = np.minimum(lat_edges[:-1], lat_edges[1:])
        lat_north = np.maximum(lat_edges[:-1], lat_edges[1:])
        if np.any(lat_south < -math.pi / 2) or np.any(lat_north > math.pi / 2):
            raise ValueError("La grilla EPSG:4326 contiene latitudes fuera del rango terrestre.")

        semi_major_m = 6_378_137.0
        flattening = 1 / 298.257223563
        eccentricity_sq = flattening * (2 - flattening)
        eccentricity = math.sqrt(eccentricity_sq)

        def latitude_integral(latitude: np.ndarray) -> np.ndarray:
            sin_latitude = np.sin(latitude)
            denominator = 1 - eccentricity_sq * sin_latitude**2
            return (
                sin_latitude / (2 * denominator)
                + np.arctanh(eccentricity * sin_latitude) / (2 * eccentricity)
            )

        longitude_width_rad = math.radians(abs(transform.a))
        area_m2 = (
            semi_major_m**2
            * (1 - eccentricity_sq)
            * longitude_width_rad
            * (latitude_integral(lat_north) - latitude_integral(lat_south))
        )
        area_ha = area_m2 / 10_000
        if not np.all(np.isfinite(area_ha)) or np.any(area_ha <= 0):
            raise ValueError("No se pudo calcular un área física positiva para las celdas EPSG:4326.")
        return area_ha

    raise ValueError(f"No se puede calcular el área de celda para el CRS {raster_crs}.")


def area_hectares_for_mask(mask: np.ndarray, row_areas_ha: np.ndarray) -> float:
    if mask.ndim != 2 or row_areas_ha.shape != (mask.shape[0],):
        raise ValueError("La máscara debe ser bidimensional y coincidir con las áreas por fila.")
    return float(np.dot(np.count_nonzero(mask, axis=1), row_areas_ha))


def align_scl_to_grid(
    scl: np.ndarray,
    destination_shape: Tuple[int, int],
    source_transform: Any,
    source_crs: Any,
    destination_transform: Any,
    destination_crs: Any
) -> np.ndarray:
    source_values = np.ma.filled(scl, 0).astype(np.uint8)
    aligned = np.zeros(destination_shape, dtype=np.uint8)
    reproject(
        source=source_values,
        destination=aligned,
        src_transform=source_transform,
        src_crs=source_crs,
        src_nodata=0,
        dst_transform=destination_transform,
        dst_crs=destination_crs,
        dst_nodata=0,
        resampling=Resampling.nearest
    )
    return aligned


def make_selection_mask(
    geometry: Optional[Dict[str, Any]],
    crs: Any,
    transform: Any,
    shape: Tuple[int, int]
) -> np.ndarray:
    if geometry is None:
        return np.ones(shape, dtype=bool)
    if not isinstance(geometry, dict) or geometry.get("type") not in {"Polygon", "MultiPolygon"}:
        raise ValueError("La selección debe ser un polígono o multipolígono.")

    projected_geometry = transform_geom("EPSG:4326", crs, geometry)
    selected = geometry_mask(
        [projected_geometry],
        out_shape=shape,
        transform=transform,
        all_touched=False,
        invert=True
    )
    if not np.any(selected):
        raise ValueError("La geometría seleccionada no contiene centros de píxel en este ráster.")
    return selected


def valid_sentinel_pixels(
    red: np.ndarray,
    nir: np.ndarray,
    scl: np.ndarray,
    selection_mask: np.ndarray
) -> np.ndarray:
    red_data = np.ma.getdata(red)
    nir_data = np.ma.getdata(nir)
    scl_data = np.ma.getdata(scl)
    arrays = (red_data, nir_data, scl_data, selection_mask)
    if any(array.shape != red_data.shape for array in arrays):
        raise ValueError("Las bandas Sentinel-2 y la máscara deben compartir la misma grilla.")

    valid = (
        selection_mask
        & ~np.ma.getmaskarray(red)
        & ~np.ma.getmaskarray(nir)
        & ~np.ma.getmaskarray(scl)
        & np.isfinite(red_data)
        & np.isfinite(nir_data)
        & (red_data != 0)
        & (nir_data != 0)
        & (red_data + nir_data > 0)
        & ~np.isin(scl_data, tuple(SCL_EXCLUDED_CLASSES))
    )
    return valid
