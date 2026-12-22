# Bitácora de cambios del proyecto

Este documento explica, en lenguaje funcional y técnico, los cambios aplicados al proyecto desde que se comenzó a trabajar sobre la nueva versión de `AG_TFI_diplo`. Se actualizará a medida que se incorporen nuevas mejoras, para que el equipo pueda entender qué se modificó, por qué se hizo y cómo se verificó.

## Contexto

El trabajo se realizó sobre la versión nueva del repositorio. El objetivo de esta etapa fue permitir que los análisis geoespaciales usen polígonos dibujados en el mapa y que los resultados se calculen sobre el área seleccionada, excluyendo píxeles satelitales no confiables. Antes, varios flujos trabajaban principalmente con el rectángulo envolvente (BBox) y el NDVI podía confundir sombras con agua.

## Cambios realizados

### 1. Selección de áreas mediante polígonos

**Necesidad:** Un rectángulo puede incluir superficies ajenas al establecimiento o cuenca que se desea analizar. Un polígono permite delinear una forma más cercana al límite real del área de interés.

**Qué se cambió:** La interfaz permite dibujar polígonos, además de rectángulos. La geometría dibujada se conserva como GeoJSON y se propaga a los análisis, en lugar de usar solamente su BBox.

**Cómo funciona:** El BBox de la geometría se sigue utilizando para localizar y leer una ventana ráster acotada. Después, el polígono se transforma al sistema de coordenadas del ráster y se rasteriza para decidir qué celdas pertenecen al área seleccionada. Se consideran las celdas cuyo centro está dentro del polígono (`all_touched=False`); por eso las hectáreas informadas son estimaciones a la resolución del ráster y no una medición vectorial exacta del área.

**Componentes relacionados:** `app.py`, `services/raster_utils.py`, `services/real_satellite_service.py`, `services/drainage_service.py` y las herramientas espaciales de `tools/`.

### 2. Aplicación de la geometría a las clasificaciones de cobertura

**Necesidad:** Al analizar solo el BBox, podían entrar en los totales píxeles ubicados fuera del polígono dibujado.

**Qué se cambió:** Los análisis de cobertura —incluidos ESA WorldCover y la clasificación Sentinel-2— aplican la geometría de selección a los píxeles considerados. Las estadísticas y las visualizaciones se limitan al área seleccionada.

**Resultado esperado:** Las hectáreas y porcentajes representan los píxeles incluidos dentro del polígono y que además pasan los controles de validez propios del análisis.

**Componentes relacionados:** `services/real_satellite_service.py` y `services/raster_utils.py`.

### 3. Máscara de calidad para Sentinel-2 con SCL

**Necesidad:** Las bandas B04 (rojo) y B08 (infrarrojo cercano) pueden contener píxeles con nubes, sombras, nieve, datos ausentes o valores defectuosos. Si se usan para calcular NDVI sin filtrarlos, el resultado puede ser engañoso.

**Qué se cambió:** El procesamiento obtiene también la banda SCL de Sentinel-2. Como SCL tiene resolución de 20 m y B04/B08 se procesan a 10 m, se alinea a la grilla de 10 m mediante vecino más cercano. Se excluyen las clases SCL 0, 1, 2, 3, 8, 9, 10 y 11, además de NoData y valores no válidos de las bandas espectrales.

**Resultado esperado:** NDVI, clases, superficies y porcentajes se calculan solo con los píxeles válidos dentro de la geometría. Si no queda ningún píxel válido, el servicio informa un error explícito en lugar de presentar estadísticas vacías como si fueran un resultado normal.

**Aclaración:** La clase con NDVI menor que 0,05 se presenta como “Cuerpos de Agua”; ya no se etiqueta como “Agua / Sombras”, porque las sombras se filtran mediante SCL antes de clasificar.

**Componentes relacionados:** `services/raster_utils.py`, `services/real_satellite_service.py`, `app.py` y `agent/core.py`.

### 4. Máscara geométrica en el análisis de elevación y drenaje

**Necesidad:** Los indicadores de pendiente, elevación y drenaje también deben corresponder al área seleccionada, aunque el cálculo del gradiente necesite el contexto que rodea al polígono.

**Qué se cambió:** Las estadísticas y las capas visuales del análisis DEM se restringen a las celdas válidas dentro del polígono. Para calcular el gradiente se conserva el contexto de la ventana BBox, de modo que el análisis no pierda información del terreno que rodea el límite.

**Resultado esperado:** El resultado cartográfico y los indicadores se limitan al área de interés, mientras que el cálculo de dirección/gradiente puede usar datos vecinos necesarios para su estimación.

**Componentes relacionados:** `services/drainage_service.py` y `services/raster_utils.py`.

### 5. Propagación de la geometría por la interfaz y el agente

**Necesidad:** No alcanzaba con que la interfaz dibujara polígonos; la geometría debía llegar hasta los servicios que ejecutan los análisis, incluso cuando estos son invocados por el asistente.

**Qué se cambió:** La aplicación agrega la geometría activa al contexto del agente y las herramientas de cobertura, clasificación Sentinel-2 y drenaje aceptan y reenvían ese GeoJSON a sus servicios.

**Resultado esperado:** La ejecución directa desde la interfaz y la ejecución a través del agente usan la misma área de selección.

**Componentes relacionados:** `app.py`, `agent/prompts.py`, `tools/__init__.py`, `tools/land_cover.py`, `tools/single_date_classifier.py` y `tools/drainage.py`.

### 6. Conservación de los controles de seguridad y cuota

**Necesidad:** Al incorporar GeoJSON en los argumentos de las herramientas, la validación del BBox y el límite de área no deben dejar de funcionar ni aceptar por error una solicitud excesivamente grande.

**Qué se cambió:** La validación extrae correctamente el BBox aunque el argumento también incluya una geometría GeoJSON anidada. Se mantiene la comprobación de la cuota de área del sandbox.

**Resultado esperado:** La geometría permite recortar los resultados, pero no reemplaza ni elude los controles de tamaño de consulta.

**Componentes relacionados:** `agent/security.py`.

### 7. Documentación técnica actualizada

**Qué se cambió:** Se actualizaron el README y el informe técnico en Markdown para describir la selección por polígono, la máscara SCL, la estimación de superficie por celdas y el uso de la envolvente BBox para leer los rásteres. También se retiraron afirmaciones que describían un calce geométrico perfecto o una lectura directa del polígono que no correspondían al flujo implementado.

**Archivos:** `README.md` e `INFORME_INTEGRAL_TFI_ISBIA.md`.

### 8. Pruebas automatizadas

**Qué se agregó:** Pruebas para verificar que:

- la máscara selecciona los centros de píxel que caen dentro del polígono;
- se rechaza una geometría que no contiene centros de píxel en la ventana ráster;
- SCL se alinea a 10 m con vecino más cercano;
- se excluyen nubes, NoData, píxeles inválidos y celdas fuera de la selección;
- el control de cuota continúa activo si el argumento incluye GeoJSON; y
- las herramientas de cobertura, clasificación individual y drenaje reenvían la geometría a sus servicios.

**Archivos:** `tests/test_raster_utils.py` y `tests/test_tool_geometry.py`.

### 9. Informe integral en formato DOCX sincronizado

**Necesidad:** El documento Word todavía describía el NDVI con una categoría de “Agua / Sombras” y no explicaba que los análisis usan una máscara geométrica ni la clasificación SCL.

**Qué se cambió:** Se actualizaron los apartados 2.2 y 4.4 del informe. El primero ahora documenta la lectura y alineación de SCL, las clases excluidas y el cálculo de NDVI solo sobre píxeles válidos. El segundo explica por separado la ventana de lectura por BBox, la máscara por polígono, la estimación de superficie a resolución ráster y el uso de contexto BBox para el gradiente del DEM.

**Resultado esperado:** La versión Word ya no contradice el funcionamiento documentado en Markdown ni el comportamiento implementado en los servicios.

**Archivo:** `INFORME_INTEGRAL_TFI_ISBIA.docx`.

### 10. Explicaciones para configurar una clasificación

**Necesidad:** Una persona sin experiencia podía encontrar confusas las opciones del diálogo “Configurar y Ejecutar Clasificación”, porque los nombres y controles no explicaban qué responde cada método.

**Qué se cambió:** Se reemplazaron los rótulos más técnicos por descripciones orientadas a la pregunta del usuario y se agregó ayuda contextual:

- **Tipos de cobertura del suelo:** explica que ESA WorldCover y Esri consultan mapas anuales ya clasificados, qué representa cada fuente y que el año no equivale a una fecha puntual.
- **Estado de la vegetación en una fecha:** explica en términos sencillos el uso de Sentinel-2 y NDVI, sus tres grupos de salida y que no identifica por sí solo el cultivo o la especie. También menciona el filtrado de nubes, sombras y píxeles inválidos con SCL.
- **Controles de tiempo y escena:** aclara año frente a rango de fechas, nubosidad de escena frente a filtrado SCL por píxel, máximo de escenas candidatas y selección de una escena para procesar.
- **Área dibujada:** distingue la envolvente BBox usada para acotar la consulta del polígono que recorta las estadísticas y el mapa final, y aclara que las hectáreas se estiman contando píxeles.

**Archivo:** `app.py`.

**Resultado esperado:** La persona puede elegir el análisis según la pregunta que quiere responder, entender los principales controles y saber qué esperar antes de ejecutar el procesamiento.

### 11. Aclaración de la estimación BBox y la resolución de 10 m

**Necesidad:** El rótulo “BBox estimada (10m)” podía interpretarse como si la selección midiera 10 m o como si la superficie informada fuera el área exacta de un polígono.

**Qué se cambió:** En el mapa y en el diálogo de clasificación, se explica que el BBox es el rectángulo que rodea la forma dibujada; que 10 m es el tamaño aproximado del píxel usado como referencia para estimar ese rectángulo; y que, en polígonos, el BBox puede abarcar terreno exterior. También se aclara que las estadísticas y los rásteres se recortan al polígono y que el DEM trabaja a 30 m.

**Archivo:** `app.py`.

**Resultado esperado:** Al cambiar el tamaño de la selección, el usuario puede distinguir la resolución fija de píxel del número variable de píxeles y hectáreas estimadas.

### 12. Primera clasificación interactiva de cobertura

**Prueba realizada:** Se ejecutó desde la interfaz la clasificación anual Esri / Impact Observatory 10 m para 2023 sobre el polígono confirmado por el usuario en British Columbia, Canadá.

**Resultado observado:** La envolvente BBox informaba 6.114,7 ha (611.466 píxeles de referencia). La clasificación dentro de la selección sumó 333.549 píxeles (aprox. 3.335,5 ha), recortados al polígono:

- Árboles (`Trees`): 314.056 píxeles, 3.140,6 ha, 94,16%.
- Agua (`Water`): 7.898 píxeles, 79,0 ha, 2,37%.
- Suelo desnudo (`Bare ground`): 7.302 píxeles, 73,0 ha, 2,19%.
- Pastizal (`Rangeland`): 4.293 píxeles, 42,9 ha, 1,29%.

**Interpretación:** La diferencia entre los píxeles de la envolvente y los clasificados dentro del polígono es consistente con el recorte por geometría. Las proporciones corresponden a las celdas clasificadas del polígono y pueden sumar 100,01% por redondeo. La clase fuente `Trees` identifica cobertura arbórea; la etiqueta de la interfaz no prueba por sí sola que el bosque sea nativo.

**Resultado esperado:** Confirmar visualmente que una clasificación interactiva llega al proveedor de datos, muestra estadísticas y limita el resultado a la selección dibujada.

### 13. Primera clasificación interactiva Sentinel-2 / NDVI

**Prueba realizada:** Se procesó en la misma selección una escena Sentinel-2B del 30/10/2026, con 3,5% de nubosidad informada para la escena y umbral NDVI de 0,35. El procesamiento aplicó la máscara de calidad SCL.

**Resultado observado:** Sobre 2.822,2 ha de superficie válida clasificada, la app informó:

- Vegetación: 279,4 ha (9,9%).
- Suelo desnudo: 2.464,8 ha (87,34%).
- Agua: 78,0 ha (2,76%).

**Interpretación:** La nubosidad indicada corresponde a la escena completa, mientras que SCL filtra píxeles individuales con nubes, sombras y otras clases no válidas. Este resultado puntual no es directamente comparable con el mapa anual Esri 2023: difieren la fuente, la fecha de observación y los píxeles válidos usados.

**Resultado esperado:** Confirmar que Sentinel-2 puede calcular NDVI en una escena real, filtrar píxeles de mala calidad y presentar superficies limitadas a la geometría dibujada.

### 14. Primera prueba interactiva de drenaje y pendientes DEM

**Prueba realizada:** Se ejecutó el análisis hidrológico de Copernicus DEM 30 m sobre la misma selección en British Columbia.

**Resultado observado:** La app presentó 3.327,6 ha de superficie válida; cotas de 820,4 a 1.219,6 m (desnivel de 399,2 m); pendiente media de 16,02% y máxima de 101,25%; y rumbo medio del flujo hacia el sureste (acimut 124,6°). La distribución por pendiente fue: plano 1,8% (58,6 ha), suave 4,5% (149,4 ha), moderado 19,7% (654,5 ha), fuerte 29,9% (995,5 ha) y muy fuerte 44,2% (1.469,5 ha). La interfaz calificó el riesgo de erosión hídrica como alto a severo.

**Aclaración:** La superficie informada depende de la grilla de 30 m y puede diferir de las estimaciones a 10 m. Durante la generación gráfica se registró el aviso `RuntimeWarning: invalid value encountered in sqrt` en el cálculo auxiliar de magnitud del flujo; las estadísticas y el panel se presentaron, pero queda pendiente investigar si el aviso afecta la visualización de los vectores.

**Comprobación visual:** En la vista ampliada se distinguieron las líneas de flujo y las zonas de pendiente dentro de la forma seleccionada; el área exterior al polígono quedó sin representar. El aviso no impidió que el gráfico se renderizara.

**Resultado esperado:** Confirmar que el análisis DEM se ejecuta en interfaz, limita sus estadísticas al área seleccionada y presenta indicadores topográficos e hidrológicos.

### 15. Pruebas de cobertura, Sentinel-2 y DEM en Valle Hermoso, Córdoba

**Selección:** Polígono dibujado por el usuario en Valle Hermoso, departamento Punilla. La envolvente BBox estimó 465,6 ha (46.556 píxeles de referencia de 10 m; aprox. 4,7 km²).

**Cobertura Esri / Impact Observatory 2023:** La clasificación dentro de la geometría sumó 283,9 ha: Pastizal / Monte / Arbustal 158,2 ha (55,71%); Bosque Nativo / Árboles 120,5 ha (42,45%); y área urbana / construida 5,2 ha (1,84%).

**Sentinel-2 / NDVI:** Se procesó Sentinel-2C del 12/11/2026, nubosidad de escena 1,2% y umbral NDVI 0,35. Sobre 283,9 ha válidas, la interfaz informó vegetación activa 267,6 ha (94,26%), suelo desnudo 16,3 ha (5,74%) y agua 0 ha. El porcentaje de nubosidad es de la escena completa; SCL filtra píxeles individuales de mala calidad. La categoría de vegetación activa en una fecha no equivale a la clase anual de cobertura Esri.

**Copernicus DEM 30 m:** La superficie válida fue 285,4 ha; cotas de 820,9 a 1.213,6 m (desnivel de 392,7 m); pendiente media 26,49% y máxima 88,16%; rumbo de flujo predominante Oeste (acimut 248,5°). El gráfico clasificó aproximadamente 0,1% plano, 0,9% suave, 12,8% moderado, 19,4% fuerte y 66,9% muy fuerte (porcentajes redondeados); la app mostró riesgo de erosión hídrica alto a severo.

**Interpretación y comprobación visual:** Las superficies informadas por Esri, Sentinel-2 y el DEM fueron cercanas entre sí, con diferencias esperables por resolución y máscara de validez; ESA WorldCover produjo luego un total mayor, registrado en el apartado 16. En la vista ampliada, líneas de drenaje y zonas de pendiente quedaron dentro del polígono y el exterior no se representó. El aviso `RuntimeWarning: invalid value encountered in sqrt` volvió a aparecer durante el cálculo gráfico auxiliar; no impidió mostrar indicadores ni gráfico.

### 16. Clasificación interactiva ESA WorldCover en Valle Hermoso

**Prueba realizada:** Se ejecutó ESA WorldCover 10 m del año 2021 sobre el mismo polígono dibujado en Valle Hermoso.

**Resultado observado:** La interfaz informó Bosque Nativo / Árboles 295,3 ha (76,34%), Matorral / Arbustal 53,9 ha (13,93%), Pastizal / Sabana 36,6 ha (9,47%) y Área Urbana / Construida 1,0 ha (0,26%); total clasificado aproximado de 386,8 ha.

**Comparación y cautela:** La interfaz informó 386,8 ha para ESA frente a 283,9 ha en Esri y Sentinel-2/NDVI. La diferencia se debió principalmente a que el cálculo asumía una superficie de 0,01 ha por píxel para ESA y Esri por igual; la grilla geográfica de ESA tiene menor área física por píxel en esta latitud. La corrección y sus límites se documentan en el apartado 20. Las leyendas de ESA y Esri tampoco son equivalentes, por lo que sus proporciones por clase requieren cautela.

### 17. Comparación Esri y ESA WorldCover del mismo año

**Prueba realizada:** Se ejecutó Esri / Impact Observatory 10 m LULC del año 2021 sobre el mismo polígono de Valle Hermoso ya usado para ESA WorldCover 2021.

**Resultado observado:** Esri informó Pastizal / Monte / Arbustal 186,7 ha (65,76%), Bosque Nativo / Árboles 91,7 ha (32,30%) y Área Urbana / Construida 5,5 ha (1,94%), con un total de 283,9 ha.

**Comparación y cautela:** Al igualar el año y mantener el polígono, la app seguía mostrando 386,8 ha para ESA y 283,9 ha para Esri. Esta diferencia nominal se explicaba principalmente por usar 0,01 ha por píxel en ambas fuentes, pese a sus diferentes sistemas de coordenadas y áreas físicas de celda. La corrección se detalla en el apartado 20; las categorías de las dos leyendas tampoco son equivalentes.

### 18. Esri 2021 en un segundo polígono: Los Puestos, Tucumán

**Selección:** Nuevo polígono en Los Puestos, departamento Leales, Tucumán. El BBox de referencia estimó 29.446,6 ha; es la superficie de la envolvente, no el área exacta del polígono.

**Resultado observado:** Esri / Impact Observatory 10 m LULC 2021 mostró en las tarjetas principales Bosque Nativo / Árboles 9.037,4 ha (43,41%), Cuerpos de Agua 5.834,6 ha (28,02%), Pastizal / Monte / Arbustal 3.844,5 ha (18,46%) y Humedales / Vegetación Inundable 1.716,8 ha (8,25%). Estas cuatro clases suman 98,14%; las clases restantes se detallan en el apartado 19.

**Comprobación posterior:** ESA WorldCover 2021 se ejecutó sobre el mismo polígono; los resultados y la comparación se registran en el apartado 19.

### 19. Comparación ESA y Esri 2021 en Los Puestos

**Prueba realizada:** Se ejecutó ESA WorldCover 2021 sobre el mismo polígono de Los Puestos usado para Esri 2021.

**Desglose completo ESA observado:**

- Árboles: 1.281.723 píxeles, 12.817,2 ha (46,83%).
- Cuerpos de agua: 791.257 píxeles, 7.912,6 ha (28,91%).
- Cultivos agrícolas: 230.225 píxeles, 2.302,2 ha (8,41%).
- Pastizal / sabana: 222.505 píxeles, 2.225,0 ha (8,13%).
- Matorral / arbustal: 204.364 píxeles, 2.043,6 ha (7,47%).
- Suelo desnudo / barbecho: 4.864 píxeles, 48,6 ha (0,18%).
- Área urbana / construida: 1.017 píxeles, 10,2 ha (0,04%).
- Humedales herbáceos: 787 píxeles, 7,9 ha (0,03%).

**Desglose completo Esri observado:**

- Árboles: 903.739 píxeles, 9.037,4 ha (43,41%).
- Cuerpos de agua: 583.455 píxeles, 5.834,6 ha (28,02%).
- Pastizal / monte / arbustal: 384.448 píxeles, 3.844,5 ha (18,46%).
- Humedales / vegetación inundable: 171.680 píxeles, 1.716,8 ha (8,25%).
- Cultivos agrícolas: 21.724 píxeles, 217,2 ha (1,04%).
- Área urbana / construida: 13.703 píxeles, 137,0 ha (0,66%).
- Suelo desnudo / barbecho: 3.293 píxeles, 32,9 ha (0,16%).

**Comparación y cautela:** ESA suma 2.736.742 píxeles y Esri 2.082.042 píxeles dentro de sus respectivas grillas y máscaras. Las áreas que la app calculó con 0,01 ha por píxel no son directamente comparables: la grilla ESA está en grados y sus celdas representan menos de 100 m² en esta latitud. Aplicando el área física aproximada de celda ESA, la superficie queda en torno a 20.815 ha, frente a 20.820 ha de Esri. El análisis del apartado 20 explica la conversión; la diferencia residual es compatible con los bordes rasterizados y el área variable de las celdas geográficas.

### 20. Verificación de grilla, área física por píxel y máscara

**Recorrido del código:** `classify_with_esa_worldcover` transforma la geometría GeoJSON al CRS del ráster y crea una máscara con `geometry_mask(..., all_touched=False)`, que incluye celdas cuyo centro cae dentro del polígono. Para las estadísticas combina esa máscara con la máscara NoData del ráster y excluye el valor cero. El conteo de clases se realiza sobre esos píxeles válidos.

**Metadatos STAC de Los Puestos:** El ítem Esri 2021 seleccionado fue `20J-2021`, con asset en EPSG:32720 y una grilla proyectada de 10 × 10 m. El ítem ESA 2021 fue `ESA_WorldCover_10m_2021_v200_S30W066`, con asset en EPSG:4326 y transformación de 0,000083333333 grados por píxel (0,3 segundos de arco). Por lo tanto, sus celdas no representan la misma superficie física aunque ambas colecciones se describan como “10 m”.

**Cálculo para Los Puestos:** A la latitud central aproximada de −27,469265°, una celda ESA equivale a unos 8,2366 × 9,2342 m, aproximadamente 0,00760591 ha. Aplicado a 2.736.742 píxeles, resulta en cerca de 20.815,4 ha. Esri suma 2.082.042 celdas de 100 m², equivalentes a 20.820,4 ha. La diferencia corregida es de unos 5 ha (0,024%), en lugar de las 6.547 ha que sugería multiplicar ambas cuentas por 0,01 ha.

**Comprobación de consistencia en Valle Hermoso:** A la latitud central aproximada de −31,148916°, una celda ESA equivale a unos 7,9463 × 9,2393 m o 0,00734185 ha. Aplicado a los aproximadamente 38.680 píxeles que corresponden a las 386,8 ha reportadas, resulta en 284,0 ha, prácticamente igual a las 283,9 ha de Esri. La superficie por celda cambia con la latitud; estos cálculos son aproximaciones geodésicas locales.

**Conclusión:** La diferencia observada en hectáreas no demuestra un error del recorte geométrico. El código aplica la geometría a cada grilla; el aparente exceso de superficie ESA se explica principalmente por convertir todas las celdas a 0,01 ha. Las cantidades de píxeles y los porcentajes entre fuentes no deben compararse como si cada celda tuviera igual área. No se modificó código durante la investigación.

### 21. Cálculo de hectáreas según el área física de cada celda

**Necesidad:** Convertir cada celda de ESA WorldCover a 0,01 ha sobreestima el área porque su ráster está en EPSG:4326; las celdas expresadas en grados cubren menos superficie física y esta varía con la latitud.

**Qué se cambió:** Las hectáreas y los porcentajes de ESA y Esri ahora se calculan ponderando las celdas por su área física. Se mantienen los conteos de celdas por clase. La interfaz informa el CRS y el rango de área de las celdas, aclara que los conteos no se comparan directamente entre fuentes y presenta una etiqueta neutral para la cantidad de celdas. Los ejes del gráfico también dejaron de afirmar que cada píxel equivale a 10 m.

**Cómo funciona:** Para rásteres proyectados se obtiene el área mediante el determinante de la transformación y el factor lineal de unidades del CRS. Para EPSG:4326 se calcula el área elipsoidal de cada fila a partir de sus límites de latitud. Las superficies y porcentajes por clase se suman con esa ponderación.

**Componentes relacionados:** `services/raster_utils.py`, `services/real_satellite_service.py`, `app.py`, `agent/core.py` y `tests/test_raster_utils.py`.

**Verificación:** Se ejecutaron 11 pruebas unitarias, incluyendo grillas proyectadas de 10 × 10 m, área geográfica variable por fila y suma ponderada por máscara; todas pasan. `compileall` y `git diff --check` finalizaron sin errores.

### 22. Comparación ESA y Esri 2021 en Los Puestos

**Área total:** Para el mismo polígono, ESA WorldCover contó 2.736.742 celdas y Esri 2.082.042. Al ponderar por el área física de sus respectivas grillas, las superficies resultaron aproximadamente 20.815 ha y 20.820 ha, una diferencia cercana a 5 ha (0,02%). La diferencia grande en el número de celdas no representa una diferencia equivalente en superficie.

**Diferencias por cobertura:** ESA informó 9.750,2 ha de árboles (46,84%) frente a 9.037,4 ha de árboles en Esri (43,41%); 6.016,9 ha de agua (28,91%) frente a 5.834,5 ha (28,02%); y 1.751,0 ha de cultivos (8,41%) frente a 217,2 ha (1,04%). Como agrupación aproximada, pastizal y matorral de ESA suman 3.246,4 ha (15,60%), frente a 3.844,5 ha (18,46%) de “Rangeland” de Esri. Las áreas urbanas/construidas fueron 7,7 ha (0,04%) en ESA y 137,0 ha (0,66%) en Esri; suelo desnudo, 37,0 ha y 32,9 ha, respectivamente.

**Interpretación:** La similitud de superficies totales confirma el efecto de las grillas en el conteo, pero las diferencias por clase muestran desacuerdos de clasificación entre los productos. Las leyendas no son idénticas: en particular, “Humedales” de ESA y “Vegetación inundable” de Esri no se consideran equivalentes directas. Sin datos de referencia en terreno no se puede determinar cuál clasificación es más correcta.

**Componentes relacionados:** resultados de ESA WorldCover 2021 y Esri / Impact Observatory 2021 en la aplicación, sobre el polígono de Los Puestos.

### 23. Comparación ESA y Esri 2021 en Valle Hermoso

**Área total y grillas:** Sobre la selección activa en Valle Hermoso, ESA mostró 37.870 celdas y un área física de 73,42–73,44 m² por celda (EPSG:4326), con cerca de 278 ha sumando las clases. Esri mostró 27.797 celdas de 100 m² (EPSG:32720), equivalentes a 277,97 ha. Las superficies totales son prácticamente iguales pese al distinto conteo.

**Diferencias por cobertura:** ESA clasificó 131,4 ha de árboles (47,26%), frente a 24,4 ha (8,79%) de Esri. Pastizal y matorral de ESA suman aproximadamente 143,0 ha (51,43%), frente a 223,2 ha (80,30%) de “Rangeland” de Esri, una equivalencia aproximada. ESA mostró 3,5 ha urbanas/construidas (1,26%) y 0,1 ha de cultivos (0,04%); Esri mostró 30,4 ha urbanas/construidas (10,92%) y no presentó celdas de cultivos en el desglose observado.

**Interpretación:** La concordancia de superficie total vuelve a validar el cálculo por área física, pero la diferencia de composición por clases es sustancial. Las grillas explican por qué varía el conteo; no explican por sí solas el desacuerdo temático. Sin una referencia independiente no se puede decidir cuál producto representa mejor el terreno.

**Componentes relacionados:** resultados de ESA WorldCover 2021 y Esri / Impact Observatory 2021 en la aplicación, sobre la selección activa de Valle Hermoso.

### 24. Comparación simultánea de ESA y Esri

**Necesidad:** Al ejecutar una segunda clasificación, el resultado anterior se reemplazaba en la interfaz, lo que obligaba a comparar manualmente los mapas y las tablas.

**Qué se cambió:** La sesión conserva por separado los últimos resultados ESA y Esri para el mismo año y selección. Cuando están disponibles ambos, muestra sus superficies, CRS, tamaño físico de celda, conteos, tablas y mapas en columnas, además de una tabla de diferencias por grupos temáticos.

**Cómo funciona:** La comparación se habilita solo si coinciden el año, el BBox y la geometría seleccionada. Cambiar o limpiar el área reinicia el par; ejecutar un año distinto tampoco mezcla resultados. Los grupos temáticos indican cuando las leyendas son aproximadas o no equivalentes.

**Componentes relacionados:** `app.py`, `services/landcover_comparison.py`, `tests/test_landcover_comparison.py` y `ideas por hacer grupo6.txt`.

**Verificación:** Se ejecutaron 13 pruebas unitarias, compilación sintáctica y `git diff --check`. También se volvió a ejecutar Esri y ESA 2021 sobre la misma selección de Valle Hermoso; la interfaz mostró ambas tablas y mapas y la comparación temática.

### 25. Resumen enfocado de urbanización

**Necesidad:** Consultar la superficie construida y su porcentaje por separado, sin reemplazar ni ocultar la clasificación completa de cobertura.

**Qué se cambió:** Se agregó un panel desplegable para ver las hectáreas y el porcentaje construido de ESA o Esri. Cuando están disponibles ambos resultados para la misma selección y año, el panel muestra los dos valores y la diferencia en hectáreas y puntos porcentuales.

**Cómo funciona:** El resumen reutiliza las clases construidas de los resultados existentes (código 50 de ESA y código 7 de Esri); no lanza un clasificador nuevo. Si el desglose no contiene esa clase, informa cero. La comparación conserva la advertencia de que las fuentes pueden discrepar y no valida cuál es más precisa.

**Componentes relacionados:** `app.py`, `services/landcover_comparison.py`, `tests/test_landcover_comparison.py` e `ideas por hacer grupo6.txt`.

**Verificación:** Las 16 pruebas unitarias pasan, incluyendo extracción de ambas clases construidas, clase ausente y colección desconocida. También pasan la compilación sintáctica de `app.py`, `services` y `tests`, y `git diff --check`.

### 26. Apartado completo de urbanización

**Necesidad:** El resumen inicial de hectáreas construidas no separaba el análisis urbano del resto de coberturas ni permitía estudiar manchas, distribución espacial o cambios entre años.

**Qué se cambió:** Se agregó una pestaña independiente de Urbanización junto a Coberturas e Hidrología. Distingue superficie construida y no construida, permite resaltar ambas en el mapa principal y muestra dos vistas paralelas: el mapa temático verde/rojo y la misma clasificación sobre calles de OpenStreetMap. Las celdas rojas son clases de cobertura, no huellas individuales de viviendas. Informa manchas conectadas de ocho vecinos con superficie y centroide, y resume los resultados en una cuadrícula relativa de 4 × 4 sectores.

**Evolución y expansión:** Se pueden seleccionar varios años disponibles de Esri; la interfaz grafica hectáreas y porcentaje construido por año y genera un mapa temático de píxeles nuevos o perdidos entre el primero y el último, junto a una segunda vista con los mismos cambios sobre imágenes satelitales Esri, centrada en la extensión comparada. La comparación alinea las grillas, usa solo la superficie válida común y comprueba que la fuente y el año devueltos coincidan con lo solicitado.

**Exportación y límites:** El CSV incluye fuente, año, balance urbano/no urbano, manchas principales, sectores y métricas de cambio. La clase de cobertura no equivale a huellas de edificios: una transición anual detectada no confirma por sí sola una construcción o demolición. La cuadrícula 4 × 4 es relativa al ráster, no a manzanas o límites administrativos.

**Componentes relacionados:** `app.py`, `services/real_satellite_service.py`, `services/urbanization_analysis.py`, `tests/test_urbanization_analysis.py` e `ideas por hacer grupo6.txt`.

**Verificación:** Las 19 pruebas unitarias pasan, incluida la separación de manchas diagonales, la comparación de áreas nuevas/perdidas sobre píxeles válidos comunes y el CSV. También pasan compilación sintáctica, diagnósticos de Pylance y `git diff --check`.

### 27. Comparación urbana entre fuentes y contexto de OpenStreetMap

**Comparación ESA / Esri:** En la pestaña Urbanización se agregó un mapa satelital con el acuerdo y desacuerdo de las clases construidas de ESA WorldCover y Esri para el mismo año y selección. Esri se alinea a la grilla de ESA con vecino más cercano; las superficies se limitan a los píxeles válidos comunes y se calculan con área física por fila. El mapa distingue acuerdo construido, acuerdo no construido, construido solo por ESA y construido solo por Esri. El desacuerdo describe diferencias entre productos, no cuál es más preciso.

**Huellas de edificios:** Se pueden consultar y dibujar polígonos de edificios mapeados en OpenStreetMap sobre imágenes satelitales Esri. La búsqueda se inicia manualmente, se recorta a la geometría elegida, se conserva en caché durante una hora y se limita a áreas de hasta 250 km², respuestas de 20 MB y 25.000 elementos. La capa incluye atribución OSM y advierte que no es catastro ni verificación oficial; se consultan huellas mapeadas como vías OSM (`ways`), por lo que la cobertura puede ser incompleta.

**Clasificación vial:** En el mismo mapa se pueden activar capas por tipo de vía (`highway`) y consultar recuentos por clase y superficie. La superficie se marca pavimentada o no pavimentada únicamente si OSM informa `surface`; un `track` no se asume de tierra cuando falta esa etiqueta. Las vías no son un inventario oficial y su cobertura también puede variar.

**Componentes relacionados:** `app.py`, `services/urbanization_analysis.py`, `services/openstreetmap_features.py`, `tests/test_urbanization_analysis.py` y `tests/test_openstreetmap_features.py`.

**Verificación:** 26 pruebas unitarias pasan, incluidas la alineación de grillas de distinta resolución, el área común, el recorte de huellas al polígono y la clasificación vial basada en etiquetas explícitas. También pasan la compilación sintáctica y `git diff --check`. No se hizo una consulta en vivo a Overpass ni una validación visual en navegador.

### 28. Consulta OSM en vivo, longitudes viales e informe HTML

**Consulta real:** Se probó Overpass en una ventana pequeña de Valle Hermoso, Córdoba (BBox `[-64.49, -31.12, -64.48, -31.11]`). La respuesta devolvió 591 huellas de edificios y 114 tramos viales; se recibió la fecha base OSM y atributos de tipo y superficie. La consulta en vivo confirma el servicio y el parseo, pero no sustituye la comprobación visual en el navegador.

**Longitudes viales:** Cada vía se recorta primero a la geometría seleccionada y su longitud se calcula segmento a segmento con distancia geodésica aproximada. La interfaz resume kilómetros por tipo de vía y por superficie etiquetada, además del conteo de tramos. En la consulta de prueba resultaron 27.333 km; 20.496 km quedaron como superficie no especificada, por lo que no se infieren como camino de tierra.

**Informe y mapa:** Se agregó un informe HTML descargable con metadatos de fuente/año/CRS/BBox, resumen urbano, tabla OSM de edificios, vías y kilómetros, limitaciones, y mapas temáticos PNG embebidos cuando están disponibles. En el mapa, cada tipo de vía se puede activar por separado; empiezan ocultos para reducir saturación. La leyenda separa color de tipo vial de las etiquetas de superficie.

**Componentes relacionados:** `app.py`, `services/openstreetmap_features.py`, `services/urbanization_report.py`, `tests/test_openstreetmap_features.py` y `tests/test_urbanization_report.py`.

**Verificación:** 29 pruebas unitarias pasan, incluida la distancia de un segmento de un grado, la longitud tras recortar al polígono, las longitudes agregadas por tipo/superficie, el informe HTML autocontenido y el escape de valores externos. Compilación y `git diff --check` correctos. La consulta en vivo devolvió 591 edificios, 114 vías y metadatos de fecha base OSM.

## Verificación realizada

- `python -m unittest discover -s tests -v`: 29 pruebas pasan.
- `python -m compileall -q app.py services tests`: compilación sintáctica correcta.
- `git diff --check`: sin errores de formato en el diff.
- La explicación nueva del BBox y los píxeles de 10 m se comprobó en la interfaz local tras recargar la aplicación.
- La clasificación de cobertura Esri / Impact Observatory 2023 se completó en la app local; se verificaron los porcentajes, superficies y conteos de píxeles dentro del polígono.
- La clasificación Sentinel-2B / NDVI del 30/10/2026 se completó en la misma selección; se verificaron el umbral aplicado y las superficies válidas por categoría.
- El análisis interactivo Copernicus DEM 30 m presentó la superficie válida, cotas, pendientes, dirección de flujo y distribución de pendientes para la selección.
- La vista ampliada del gráfico DEM mostró líneas de flujo y zonas de pendiente dentro de la geometría seleccionada.
- En Valle Hermoso se completaron Esri 2023, Sentinel-2C / NDVI del 12/11/2026 y Copernicus DEM 30 m; la vista ampliada confirmó que los gráficos se recortan al polígono.
- ESA WorldCover 2021 y Esri 2021 se compararon en Valle Hermoso; la diferencia nominal de hectáreas se explicó por el área física distinta de los píxeles ESA en EPSG:4326.
- Esri 2021 se ejecutó en un segundo polígono de Los Puestos, Tucumán, como preparación para repetir allí la comparación con ESA.
- Se abrieron los desgloses completos de ESA y Esri 2021 en Los Puestos y se verificaron las superficies y cantidades de píxeles por clase; los metadatos STAC confirmaron sus grillas y CRS distintos.
- Se abrió el diálogo en la aplicación local y se verificaron las explicaciones de los modos de cobertura y Sentinel-2; no se lanzó una nueva clasificación durante esta comprobación.
- El DOCX actualizado se pudo volver a abrir y se verificó que conserva los estilos de títulos y viñetas; las afirmaciones antiguas sobre “Agua / Sombras” y calce geométrico perfecto ya no aparecen.
- Se realizaron pruebas integradas con datos reales de Sentinel-2, ESA WorldCover y Copernicus DEM; los resultados quedaron recortados a la geometría seleccionada.
- La consulta real al catálogo STAC confirmó que las escenas Sentinel-2 probadas disponen del asset SCL.
- La aplicación local respondió HTTP 200. Como la clave disponible no estaba registrada en esta copia, se autorizaron tres reingresos con credenciales temporales locales de rol usuario, cada una limitada a 5 consultas. Las credenciales se eliminaron del almacén tras iniciar sesión; la sesión actual permanece activa con la última credencial ya retirada. Las pruebas interactivas de los apartados 12 a 20 se ejecutaron desde la interfaz durante estos reingresos.

## Estado de publicación

Los cambios descritos están en el árbol de trabajo local. No se creó un commit ni se enviaron cambios al repositorio remoto. Las versiones Markdown y DOCX del informe integral están sincronizadas en los apartados actualizados.

## Cómo registrar los próximos cambios

Para cada nueva mejora, agregar una sección al principio de **“Cambios realizados”** con:

1. **Necesidad:** qué problema o limitación motivó el cambio.
2. **Qué se cambió:** comportamiento nuevo o corregido.
3. **Cómo funciona:** detalle técnico necesario para entenderlo.
4. **Resultado esperado:** qué cambia para el usuario o para el análisis.
5. **Componentes relacionados:** archivos o módulos modificados.
6. **Verificación:** pruebas, comandos o comprobaciones ejecutadas y sus resultados.

