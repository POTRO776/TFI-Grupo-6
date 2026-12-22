"""Comparación temática aproximada entre las leyendas ESA WorldCover y Esri LULC."""
from typing import Any, Dict, List, Tuple


_CLASS_GROUPS: Tuple[Tuple[str, Tuple[int, ...], Tuple[int, ...], str], ...] = (
    ("Árboles", (10,), (2,), "Correspondencia aproximada entre leyendas."),
    ("Agua", (80,), (1,), "Correspondencia aproximada entre leyendas."),
    (
        "Pastizal y matorral / Rangeland",
        (20, 30),
        (11,),
        "ESA separa dos clases que Esri agrupa como Rangeland."
    ),
    ("Cultivos", (40,), (5,), "Correspondencia aproximada entre leyendas."),
    ("Áreas construidas", (50,), (7,), "Correspondencia aproximada entre leyendas."),
    ("Suelo desnudo", (60,), (8,), "Correspondencia aproximada entre leyendas."),
    (
        "Humedales / vegetación inundable",
        (90,),
        (4,),
        "No son categorías equivalentes directas."
    ),
)

_BUILT_UP_CODE_BY_COLLECTION = {
    "esa-worldcover": 50,
    "io-lulc-annual-v02": 7,
}


def _aggregate_classes(result: Dict[str, Any], codes: Tuple[int, ...]) -> Dict[str, float]:
    classes = result.get("coberturas")
    if not isinstance(classes, dict):
        raise ValueError("El resultado debe contener un desglose de coberturas.")

    selected = [
        item for item in classes.values()
        if isinstance(item, dict) and item.get("codigo") in codes
    ]
    return {
        "hectareas": sum(float(item.get("hectareas", 0)) for item in selected),
        "porcentaje": sum(float(item.get("porcentaje", 0)) for item in selected),
        "pixeles": sum(int(item.get("pixeles", 0)) for item in selected),
    }


def summarize_urbanization(result: Dict[str, Any]) -> Dict[str, float]:
    """Extrae la clase de superficie construida del resultado anual de cobertura."""
    collection = result.get("coleccion_stac")
    if collection not in _BUILT_UP_CODE_BY_COLLECTION:
        raise ValueError(f"No hay una clase urbana conocida para la colección {collection!r}.")

    metrics = _aggregate_classes(result, (_BUILT_UP_CODE_BY_COLLECTION[collection],))
    return {
        "hectareas": metrics["hectareas"],
        "porcentaje": metrics["porcentaje"],
        "pixeles": metrics["pixeles"],
    }


def compare_landcover_classes(
    esa_result: Dict[str, Any],
    esri_result: Dict[str, Any]
) -> List[Dict[str, Any]]:
    """Compara superficies por grupos explícitos de códigos de ambas leyendas."""
    comparison = []
    for label, esa_codes, esri_codes, note in _CLASS_GROUPS:
        esa = _aggregate_classes(esa_result, esa_codes)
        esri = _aggregate_classes(esri_result, esri_codes)
        if esa["pixeles"] == 0 and esri["pixeles"] == 0:
            continue

        comparison.append({
            "categoria": label,
            "esa_hectareas": esa["hectareas"],
            "esa_porcentaje": esa["porcentaje"],
            "esri_hectareas": esri["hectareas"],
            "esri_porcentaje": esri["porcentaje"],
            "diferencia_hectareas": esa["hectareas"] - esri["hectareas"],
            "diferencia_porcentual": esa["porcentaje"] - esri["porcentaje"],
            "nota": note,
        })
    return comparison
