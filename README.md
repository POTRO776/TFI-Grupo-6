# TFI_Grupo_6_2026: Clasificación de Coberturas del suelo con Agentes IA

**Trabajo Final Integrador (TFI)**  
*Diplomatura Universitaria en Ingeniería de Soluciones Basadas en Inteligencia Artificial (ISBIA) - Lidesia*  
**FCEFyN - Universidad Nacional de Córdoba (UNC) / Grupo_6_2026**

---

## 1. Descripción del Proyecto

Esta aplicación es una plataforma interactiva de teledetección asistida por Inteligencia Artificial y Agentes ReAct (*Reasoning + Acting*), diseñada como protocolo para profesionales de las áreas agronómica, hídrica y ambiental:

1. **Modelos de IA de Cobertura Terrestre (ESA WorldCover 10m - Deep Learning):** Clasificación multiclase en 8+ categorías taxonómicas a 10 metros de resolución espacial (*Bosque Nativo/Árboles, Cultivos Agrícolas, Matorral, Pastizales, Suelo Desnudo, Construido, Agua, Humedales*).
2. **Procesador Radiométrico Sentinel-2 L2A (10m) con Selector Histórico:** Consulta escenas históricas vía STAC y Cloud-Optimized GeoTIFFs (COGs), calcula NDVI con B04 (Rojo) y B08 (NIR), y aplica la banda SCL para excluir nubes, sombras, nieve, píxeles defectuosos y NoData.
3. **Visor Cartográfico Multicapa con Georreferenciación Estable:** Selector de capas base (Google Híbrido, Google Maps Calles, Google Terreno, Google Satélite Puro, OpenStreetMap, Esri World Imagery), dibujo de rectángulos o polígonos y persistencia del encuadre territorial.
4. **Geocodificación Administrativa Oficial en Argentina:** Detección automática de Provincia, Departamento/Partido y Municipio (API Georef IGN Argentina con fallback a OSM).
5. **Asistente (Consultas y RAG):** Diálogo interactivo para interpretar diagnósticos cuantitativos de cobertura (hectáreas y porcentajes exactos) y consultar la documentación del stack tecnológico y guías de intervención.
6. **Capas de Ingeniería de IA (Agent Harness, Ciberseguridad OWASP, Sandbox y Contenedores):** Orquestación con telemetría y banco de evaluación automatizado (*Golden Dataset*), Guardrails de entrada/salida, aislamiento de recursos satelitales y contenerización con Docker.

---

## 2. Estructura Modular del Proyecto

```text
AG_TFI_diplo/
│
├── app.py                      # Frontend Web interactivo (Streamlit + Folium + Auditoría Harness)
├── main.py                     # Demostración en consola / CLI
├── eval_harness.py             # Ejecutor CLI del Agent Evaluation Harness y Seguridad
├── config.py                   # Configuración central, rutas y parámetros
├── requirements.txt            # Dependencias completas del proyecto
├── Dockerfile                  # Contenedor endurecido (non-root appuser + GDAL)
├── docker-compose.yml          # Orquestación con límites de RAM/CPU y Sandbox de volúmenes
├── INFORME_ARQUITECTONICO_TFI.md   # Informe Arquitectónico de Ingeniería de IA (Markdown)
├── INFORME_ARQUITECTONICO_TFI.docx # Informe Arquitectónico listo para entrega (Word)
├── ejecutar_app.bat            # Iniciador automático en 1 clic (Windows)
├── ejecutar_app.sh             # Iniciador automático para Mac / Linux
├── INSTRUCCIONES_COMPARTIR.md  # Guía para compartir vía Google Drive
├── README.md                   # Documentación técnica general
│
├── services/                   # Motores de IA y Conexión Satelital
│   ├── __init__.py
│   ├── real_satellite_service.py # Inferencia LULC 10m y procesamiento Sentinel-2 COG/SCL
│   ├── raster_utils.py         # Máscaras de selección y validación de píxeles SCL
│   ├── drainage_service.py     # Modelado hidrológico y pendientes (Copernicus DEM 30m)
│   └── geo_admin_service.py    # Geocodificación inversa (IGN Georef Argentina)
│
├── agent/                      # Núcleo del Asistente ReAct, Harness y Ciberseguridad
│   ├── core.py                 # GeoReActAgent + Runtime Harness con telemetría
│   ├── security.py             # Guardrails OWASP LLM (Prompt Injection, Secretos y Sandbox)
│   ├── harness.py              # Evaluation Harness automatizado (Golden Dataset)
│   ├── prompts.py              # System Prompt especializado para Grupo_6_2026
│   └── parser.py               # Extracción determinista de herramientas y respuestas
│
├── tools/                      # Herramientas modulares con Sandbox de Ejecución
│   ├── base.py                 # Dataclass Tool (con Timeout y validación Sandbox) y ToolRegistry
│   ├── land_cover.py           # Invocación de modelo IA ESA WorldCover
│   ├── drainage.py             # Herramienta de red de drenaje y erosión hídrica
│   ├── geo_catalog.py          # Consulta al catálogo satelital STAC
│   ├── single_date_classifier.py # Procesamiento de bandas B04/B08 Sentinel-2
│   ├── timeseries.py           # Series temporales de NDVI y detección de tendencias
│   ├── rag_search.py           # Búsqueda RAG en el stack y guías técnicas
│   └── visualizer.py           # Generación de gráficos temporales
│
├── rag/                        # Base de Conocimiento Documental (RAG)
│   ├── vector_store.py         # Motor de recuperación documental local
│   └── data/
│       └── corpus_ejemplo.txt  # Documentación del stack, seguridad, harness y métodos
│
└── outputs/                    # Rásters clasificados y mapas generados (Filesystem Jail)
```

---

## 3. Puesta en Marcha

### Opción 1: Ejecución en 1 Clic (Windows)
Hacer doble clic sobre el archivo **`ejecutar_app.bat`**.

### Opción 2: Ejecución en 1 Clic (Mac / Linux)
```bash
chmod +x ejecutar_app.sh
./ejecutar_app.sh
```

### Opción 3: Ejecución Manual
1. **Crear y activar entorno virtual:**
   ```bash
   python -m venv venv
   venv\Scripts\activate   # Windows
   # source venv/bin/activate  # Mac / Linux
   ```
2. **Instalar dependencias:**
   ```bash
   pip install -r requirements.txt
   ```
3. **Ejecutar Streamlit:**
   ```bash
   streamlit run app.py
   ```

---

## 4. Flujo de Uso
1. **Delimitar el Área de Interés:** Dibujar un rectángulo o polígono sobre el mapa satelital.
2. **Seleccionar el Motor y la Fecha:**
   - **ESA WorldCover 10m:** Seleccionar año de referencia (2021 / 2020) y presionar *Ejecutar Modelo de IA*.
   - **Sentinel-2 L2A (NDVI):** Seleccionar año histórico, filtrar nubosidad, elegir la escena de la lista y presionar *Procesar Bandas*. La máscara SCL se alinea a la grilla de 10 m de B04/B08 con vecino más cercano.
3. **Analizar los Resultados:** Visualizar las métricas en hectáreas, la tabla de coberturas y la capa proyectada directamente sobre el mapa sin perder el zoom ni la extensión territorial.
4. **Consultar al Asistente:** Utilizar los botones de consulta rápida (*Diagnóstico de Coberturas* o *Stack y Arquitectura*) o formular preguntas personalizadas.

### Máscaras espaciales y Sentinel-2

- El BBox de la selección se usa para consultar las escenas y aplicar el límite preventivo de carga. El ráster y las estadísticas se restringen además a la geometría dibujada, tanto para las clasificaciones de cobertura como para el análisis del DEM.
- La geometría se rasteriza en la grilla de cada fuente: se incluyen píxeles cuyo centro cae dentro del polígono (`all_touched=False`). Las hectáreas son estimaciones a partir de celdas válidas de 10 m (Sentinel/LULC) o de la resolución del DEM; no representan el área geodésica vectorial exacta y el borde queda sujeto a la resolución del ráster.
- Para Sentinel-2, la banda SCL de 20 m se reproyecta a la grilla B04/B08 de 10 m con vecino más cercano. Se excluyen las clases SCL **0, 1, 2, 3, 8, 9, 10 y 11** (NoData, píxeles defectuosos, áreas oscuras/sombras, nubes, cirros y nieve/hielo), además de NoData y valores no válidos de B04/B08. Los porcentajes de cobertura se calculan sobre los píxeles restantes.
- En el análisis de drenaje, los indicadores se resumen sobre las celdas DEM válidas dentro de la geometría; el gradiente se calcula usando la ventana BBox para conservar contexto topográfico cerca de sus bordes.
