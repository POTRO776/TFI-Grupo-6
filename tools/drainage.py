"""
Herramienta de Análisis Hidrológico, Red de Drenaje Superficial y Pendientes
"""
import json
from services.drainage_service import analyze_drainage_and_slope, DEFAULT_BBOX

def analyze_drainage_network(tool_input: str) -> str:
    """
    Calcula la red de líneas de drenaje hídrico superficial, pendientes (%), orientación y dirección de flujo,
    y evaluación de riesgo de erosión hídrica a partir de Copernicus DEM 30m.
    Input esperado: BBox | geometría GeoJSON opcional
    Ejemplo: Action: red_drenaje_hidrico | [-62.8, -30.7, -62.5, -30.5] | {"type":"Polygon",...}
    """
    parts = [part.strip() for part in tool_input.strip().split("|")]
    bbox = DEFAULT_BBOX
    selection_geometry = None

    if parts and "[" in parts[0] and "]" in parts[0]:
        try:
            start = parts[0].index("[")
            end = parts[0].rindex("]") + 1
            bbox = json.loads(parts[0][start:end])
        except json.JSONDecodeError as e:
            return json.dumps({"status": "error", "mensaje": f"BBox inválido: {e}"}, ensure_ascii=False)

    try:
        if len(parts) > 1 and parts[1]:
            selection_geometry = json.loads(parts[1])
            if (
                not isinstance(selection_geometry, dict)
                or selection_geometry.get("type") not in {"Polygon", "MultiPolygon"}
            ):
                raise ValueError("La geometría opcional debe ser un GeoJSON Polygon o MultiPolygon.")

        resultado = analyze_drainage_and_slope(
            bbox=bbox,
            selection_geometry=selection_geometry
        )
    except (json.JSONDecodeError, ValueError) as e:
        return json.dumps({"status": "error", "mensaje": f"Entrada geoespacial inválida: {e}"}, ensure_ascii=False)
    except Exception as e:
        return json.dumps({
            "status": "error",
            "mensaje": f"Error al calcular la red de drenaje superficial: {str(e)}"
        }, ensure_ascii=False)
    return json.dumps(resultado, indent=2, ensure_ascii=False)
