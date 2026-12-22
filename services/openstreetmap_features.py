"""OpenStreetMap building-footprint and road retrieval for bounded study areas."""
import json
import math
from typing import Any, Dict, Optional, Sequence, Tuple
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from shapely.errors import GEOSException
from shapely.geometry import LineString, MultiLineString, MultiPolygon, Polygon, mapping, shape


OVERPASS_URL = "https://overpass-api.de/api/interpreter"
MAX_BBOX_AREA_KM2 = 250.0
MAX_RESPONSE_BYTES = 20 * 1024 * 1024
MAX_OSM_FEATURES = 25_000

_ROAD_TYPE_LABELS = {
    "motorway": "Autopista",
    "motorway_link": "Acceso a autopista",
    "trunk": "Ruta troncal",
    "trunk_link": "Acceso a ruta troncal",
    "primary": "Ruta principal",
    "primary_link": "Acceso a ruta principal",
    "secondary": "Ruta secundaria",
    "secondary_link": "Acceso a ruta secundaria",
    "tertiary": "Ruta terciaria",
    "tertiary_link": "Acceso a ruta terciaria",
    "residential": "Calle residencial",
    "living_street": "Calle de convivencia",
    "unclassified": "Vía sin clasificación",
    "service": "Calle de servicio",
    "track": "Camino rural (track)",
    "road": "Vía sin clasificar",
    "pedestrian": "Vía peatonal",
    "footway": "Sendero peatonal",
    "path": "Sendero",
    "cycleway": "Ciclovía",
    "bridleway": "Camino ecuestre",
    "steps": "Escaleras",
}
_PAVED_SURFACES = {
    "paved", "asphalt", "concrete", "concrete:lanes", "concrete:plates",
    "paving_stones", "sett", "cobblestone", "metal", "wood", "rubber",
}
_UNPAVED_SURFACES = {
    "unpaved", "compacted", "fine_gravel", "gravel", "pebblestone",
    "dirt", "earth", "ground", "grass", "sand", "mud", "clay", "rock", "stone",
}
_EARTH_RADIUS_M = 6_371_008.8


class OpenStreetMapError(RuntimeError):
    """Raised when an OpenStreetMap query cannot be completed safely."""


def _validated_bbox(bbox: Sequence[float]) -> Tuple[float, float, float, float]:
    if len(bbox) != 4:
        raise ValueError("El área para consultar OpenStreetMap debe ser un BBox de cuatro coordenadas.")
    min_lon, min_lat, max_lon, max_lat = (float(value) for value in bbox)
    if not all(math.isfinite(value) for value in (min_lon, min_lat, max_lon, max_lat)):
        raise ValueError("El BBox contiene coordenadas no finitas.")
    if not (-180 <= min_lon < max_lon <= 180 and -90 <= min_lat < max_lat <= 90):
        raise ValueError("El BBox debe respetar el orden [longitud mínima, latitud mínima, longitud máxima, latitud máxima].")

    middle_latitude = math.radians((min_lat + max_lat) / 2)
    width_km = (max_lon - min_lon) * 111.32 * abs(math.cos(middle_latitude))
    height_km = (max_lat - min_lat) * 111.32
    if width_km * height_km > MAX_BBOX_AREA_KM2:
        raise ValueError(
            f"La consulta de OpenStreetMap se limita a áreas de hasta {MAX_BBOX_AREA_KM2:.0f} km². "
            "Dibujá un área más acotada para continuar."
        )
    return min_lon, min_lat, max_lon, max_lat


def _polygonal_geometry(geometry):
    if geometry.is_empty:
        return None
    if geometry.geom_type == "Polygon":
        return geometry
    if geometry.geom_type == "MultiPolygon":
        return geometry

    polygons = []
    for part in getattr(geometry, "geoms", []):
        if part.geom_type == "Polygon":
            polygons.append(part)
        elif part.geom_type == "MultiPolygon":
            polygons.extend(part.geoms)
    if not polygons:
        return None
    return MultiPolygon(polygons) if len(polygons) > 1 else polygons[0]


def _lineal_geometry(geometry):
    if geometry.is_empty:
        return None
    if geometry.geom_type == "LineString":
        return geometry
    if geometry.geom_type == "MultiLineString":
        return geometry

    lines = []
    for part in getattr(geometry, "geoms", []):
        if part.geom_type == "LineString":
            lines.append(part)
        elif part.geom_type == "MultiLineString":
            lines.extend(part.geoms)
    if not lines:
        return None
    return MultiLineString(lines) if len(lines) > 1 else lines[0]


def _selected_geometry(selection_geometry: Optional[Dict[str, Any]]):
    if not selection_geometry:
        return None
    try:
        selection = shape(selection_geometry)
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("La geometría seleccionada no tiene un formato GeoJSON válido.") from exc
    if not selection.is_valid:
        selection = selection.buffer(0)
    if selection.is_empty or selection.geom_type not in {"Polygon", "MultiPolygon"}:
        raise ValueError("La geometría seleccionada debe ser un polígono válido.")
    return selection


def _surface_label(surface: str) -> str:
    if surface in _PAVED_SURFACES:
        return "Pavimentada (etiqueta explícita)"
    if surface in _UNPAVED_SURFACES:
        return "No pavimentada (etiqueta explícita)"
    if surface:
        return "Otra etiqueta de superficie"
    return "Superficie no especificada"


def _line_length_km(geometry) -> float:
    if geometry.geom_type == "LineString":
        lines = [geometry]
    elif geometry.geom_type == "MultiLineString":
        lines = list(geometry.geoms)
    else:
        return 0.0

    length_m = 0.0
    for line in lines:
        coordinates = list(line.coords)
        for (lon1, lat1), (lon2, lat2) in zip(coordinates, coordinates[1:]):
            lat1_rad = math.radians(lat1)
            lat2_rad = math.radians(lat2)
            delta_lat = lat2_rad - lat1_rad
            delta_lon = math.radians(lon2 - lon1)
            haversine = (
                math.sin(delta_lat / 2) ** 2
                + math.cos(lat1_rad) * math.cos(lat2_rad) * math.sin(delta_lon / 2) ** 2
            )
            length_m += 2 * _EARTH_RADIUS_M * math.asin(math.sqrt(min(1.0, haversine)))
    return length_m / 1000


def _parse_osm_features(
    payload: Dict[str, Any],
    selection_geometry: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise OpenStreetMapError("OpenStreetMap devolvió una respuesta JSON con formato inesperado.")
    if payload.get("remark"):
        raise OpenStreetMapError(f"OpenStreetMap no pudo completar la consulta: {payload['remark']}")
    elements = payload.get("elements")
    if not isinstance(elements, list):
        raise OpenStreetMapError("La respuesta de OpenStreetMap no contiene una lista de elementos.")

    selection = _selected_geometry(selection_geometry)

    building_features = []
    building_types: Dict[str, int] = {}
    road_features = []
    road_types: Dict[str, int] = {}
    surface_types: Dict[str, int] = {}
    road_length_by_type: Dict[str, float] = {}
    road_length_by_surface: Dict[str, float] = {}
    for element in elements:
        if element.get("type") != "way":
            continue
        tags = element.get("tags", {})
        building_type = tags.get("building")
        highway = tags.get("highway")
        points = element.get("geometry")
        if not isinstance(points, list):
            continue
        if not building_type and not highway:
            continue
        try:
            coordinates = [(float(point["lon"]), float(point["lat"])) for point in points]
        except (KeyError, TypeError, ValueError) as exc:
            raise OpenStreetMapError("OpenStreetMap devolvió un elemento con coordenadas inválidas.") from exc

        element_id = str(element.get("id", ""))
        name = str(tags.get("name", ""))
        if not all(
            math.isfinite(longitude)
            and math.isfinite(latitude)
            and -180 <= longitude <= 180
            and -90 <= latitude <= 90
            for longitude, latitude in coordinates
        ):
            raise OpenStreetMapError("OpenStreetMap devolvió coordenadas fuera del rango geográfico.")

        if (
            building_type
            and str(building_type).lower() != "no"
            and len(coordinates) >= 4
            and coordinates[0] == coordinates[-1]
        ):
            footprint = Polygon(coordinates)
            if not footprint.is_valid:
                footprint = footprint.buffer(0)
            footprint = _polygonal_geometry(footprint)
            if footprint is not None and footprint.area <= 0:
                footprint = None
            if footprint is not None and selection is not None:
                try:
                    footprint = _polygonal_geometry(footprint.intersection(selection))
                except GEOSException as exc:
                    raise OpenStreetMapError("No se pudo recortar una huella al área seleccionada.") from exc
            if footprint is not None:
                building_features.append({
                    "type": "Feature",
                    "id": f"way/{element_id}",
                    "geometry": mapping(footprint),
                    "properties": {
                        "osm_id": element_id,
                        "building": str(building_type),
                        "name": name,
                        "levels": str(tags.get("building:levels", "")),
                        "height": str(tags.get("height", "")),
                    },
                })
                building_types[str(building_type)] = building_types.get(str(building_type), 0) + 1

        if highway and len(coordinates) >= 2:
            road = LineString(coordinates)
            if selection is not None:
                road = road.intersection(selection)
            road = _lineal_geometry(road)
            if road is not None:
                surface = str(tags.get("surface", "")).strip().lower()
                length_km = _line_length_km(road)
                road_type = str(highway)
                road_label = _ROAD_TYPE_LABELS.get(road_type, "Otra vía OSM")
                surface_status = _surface_label(surface)
                road_features.append({
                    "type": "Feature",
                    "id": f"way/{element_id}",
                    "geometry": mapping(road),
                    "properties": {
                        "osm_id": element_id,
                        "highway": road_type,
                        "road_type": road_label,
                        "surface": surface or "No especificada",
                        "surface_status": surface_status,
                        "name": name,
                        "length_km": round(length_km, 4),
                    },
                })
                road_types[road_label] = road_types.get(road_label, 0) + 1
                surface_types[surface_status] = surface_types.get(surface_status, 0) + 1
                road_length_by_type[road_label] = road_length_by_type.get(road_label, 0.0) + length_km
                road_length_by_surface[surface_status] = (
                    road_length_by_surface.get(surface_status, 0.0) + length_km
                )

        if len(building_features) + len(road_features) > MAX_OSM_FEATURES:
            raise OpenStreetMapError(
                f"La consulta supera el límite de {MAX_OSM_FEATURES:,} elementos. "
                "Dibujá un área más acotada para continuar."
            )

    metadata = payload.get("osm3s") or {}
    if not isinstance(metadata, dict):
        raise OpenStreetMapError("OpenStreetMap devolvió metadatos con formato inesperado.")
    return {
        "buildings": {"type": "FeatureCollection", "features": building_features},
        "building_count": len(building_features),
        "building_types": building_types,
        "roads": {"type": "FeatureCollection", "features": road_features},
        "road_count": len(road_features),
        "road_types": road_types,
        "surface_types": surface_types,
        "road_length_km": round(sum(road_length_by_type.values()), 3),
        "road_length_by_type": {
            label: round(length, 3) for label, length in sorted(road_length_by_type.items())
        },
        "road_length_by_surface": {
            label: round(length, 3) for label, length in sorted(road_length_by_surface.items())
        },
        "osm_timestamp": metadata.get("timestamp_osm_base", ""),
        "attribution": "© OpenStreetMap contributors (ODbL)",
    }


def fetch_osm_features(
    bbox: Sequence[float],
    selection_geometry: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    """Fetch mapped building and highway ways from Overpass."""
    min_lon, min_lat, max_lon, max_lat = _validated_bbox(bbox)
    south, west, north, east = min_lat, min_lon, max_lat, max_lon
    query = (
        "[out:json][timeout:30][maxsize:20971520];"
        "("
        f'way["building"]({south:.7f},{west:.7f},{north:.7f},{east:.7f});'
        f'way["highway"]({south:.7f},{west:.7f},{north:.7f},{east:.7f});'
        ");"
        "out geom;"
    )
    request = Request(
        OVERPASS_URL,
        data=urlencode({"data": query}).encode("utf-8"),
        headers={
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "User-Agent": "Grupo6-Urbanization-Analysis/1.0",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=45) as response:
            raw_payload = response.read(MAX_RESPONSE_BYTES + 1)
    except TimeoutError as exc:
        raise OpenStreetMapError(
            "La consulta a OpenStreetMap superó el tiempo de espera. Probá con un área más pequeña."
        ) from exc
    except HTTPError as exc:
        raise OpenStreetMapError(
            f"El servidor de OpenStreetMap respondió con HTTP {exc.code}."
        ) from exc
    except URLError as exc:
        raise OpenStreetMapError(
            "No se pudo conectar con OpenStreetMap. Probá más tarde o con un área más pequeña."
        ) from exc
    except OSError as exc:
        raise OpenStreetMapError("No se pudo leer la respuesta de OpenStreetMap.") from exc

    if len(raw_payload) > MAX_RESPONSE_BYTES:
        raise OpenStreetMapError(
            "La respuesta de OpenStreetMap supera el límite de tamaño. Dibujá un área más pequeña."
        )
    try:
        payload = json.loads(raw_payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OpenStreetMapError("OpenStreetMap devolvió una respuesta JSON inválida.") from exc

    return _parse_osm_features(payload, selection_geometry)
