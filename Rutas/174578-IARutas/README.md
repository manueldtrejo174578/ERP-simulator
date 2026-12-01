# Agente de Desviación de Tiempos Reales vs Estándar en Hojas de Ruta (174578)

Módulo **Rutas** del ERP-simulator (*TechAssembly S.A.*).

| | |
|---|---|
| Matrícula | 174578 |
| Tema asignado | Rutas (hojas de ruta) |
| Rama | `feature/174578` |
| Tecnologías | Python, Neo4j, Cypher, Knowledge Graph, sistema experto, planeación, GitHub Actions |

## 1. Problema

Cada operación de una hoja de ruta tiene un **tiempo estándar** de preparación y de ejecución
(`tiempo_preparacion_min` y `tiempo_ejecucion_min` en `Rutas/Scheme.sql`). Con esos tiempos el
ERP calcula el *Total Run Time* (D2), las fechas de las etapas (B3), la carga de los centros y
el costo planificado de cada orden.

Los estándares se capturan una vez, al crear la hoja, y **nadie los compara contra lo que la
planta realmente tarda**. La planta sí reporta los tiempos reales en mensajes ISA-95
(`OperationsResponse` / `SegmentResponse`, como `172122_gaming_pc_ruta_isa95.json`), pero esa
información no regresa a la hoja de ruta. Si un estándar está mal, todas las órdenes futuras
se planean mal: fechas que no se cumplen, capacidad que no existe o capacidad ociosa.

## 2. Objetivo

Cerrar el ciclo entre la planta y el maestro de rutas. Con los reportes de un periodo, el agente:

1. Calcula el tiempo real por pieza de cada operación y su desviación contra el estándar.
2. Separa los reportes anómalos (paros, errores de captura) para que no contaminen el cálculo.
3. Distingue una **desviación sistemática** (el estándar está mal) de un **proceso inestable**
   (el método no está estandarizado y cambiar el número no sirve).
4. Propone una **nueva versión** de la hoja de ruta en `BORRADOR` con los tiempos corregidos,
   respetando las reglas del módulo: la versión liberada no se modifica (RN-13), las órdenes ya
   liberadas conservan su ruta (F3) y quien crea no es quien aprueba (RN-12).
5. Emite alertas, recomendaciones, aprobaciones y escalamientos al `INGENIERO_PROCESOS`,
   `JEFE_PRODUCCION` o `PLANEADOR` (roles de `Scheme.sql`).

**Diferencia con los otros agentes de Rutas:** 172122 y 178218 manejan el ciclo de vida y
versionado de la hoja; 178920 la orquesta con un LLM; 182735 (RutaGuard) vigila el despacho
de órdenes liberadas; 175329 detecta centros saturados; 184814 programa fechas y costea
órdenes; 183636 construye el modelo de datos. Todos **usan** los tiempos estándar como dato de
entrada; este agente es el único que **verifica si esos estándares son correctos** con los
reportes reales de la planta y propone corregirlos.

## 3. Arquitectura

```mermaid
flowchart LR
    I[Reportes ISA-95<br/>SegmentResponse] --> A[Lectura y<br/>aplanado]
    D[Hojas de ruta, centros,<br/>órdenes] --> K
    A --> K[(Neo4j<br/>Knowledge Graph)]
    K -->|Cypher: tiempos por operación| H[Hechos]
    H --> SE[Sistema experto<br/>R01 a R09]
    SE --> PL[Planificador<br/>nueva versión de la hoja]
    SE --> AC[Alertas, recomendaciones,<br/>aprobaciones, escalamientos]
    PL --> K
    AC --> K
    AC --> E[evidencias/<br/>reporte .md y .json]
    PL --> E
```

### Modelo del grafo

```mermaid
graph LR
    OP[OrdenProduccion] -->|USA_RUTA| HR[HojaRuta]
    HR -->|TIENE_OPERACION| O1[Operacion]
    O1 -->|SIGUIENTE| O2[Operacion]
    O1 -->|SE_REALIZA_EN| CT[CentroTrabajo]
    R[ReporteEjecucion] -->|REPORTA| O1
    R -->|DE_ORDEN| OP
    D[DecisionTiempo] -->|SOBRE| O1
    PV[PropuestaVersion] -->|VERSION_DE| HR
    PV -->|CAMBIA| O1
```

Todos los nodos llevan `modulo: 'RUTAS_TIEMPOS_174578'`; el agente solo borra y recrea sus
propios datos si la base de Neo4j se comparte con otros equipos.

## 4. Cálculos

- **Ejecución real de un segmento** = (`ActualEndTime` − `ActualStartTime`) − preparación
  reportada en `SegmentData` `SetupTimeMin`.
- **Minutos reales por pieza** = ejecución real / piezas producidas (`MaterialProducedActual`).
- **Factor** = minutos reales por pieza / estándar. Si el factor es mayor que 2 o menor que 0.5,
  el reporte es **anómalo** y se excluye.
- Con los reportes válidos: media, mediana, **coeficiente de variación** (desviación estándar /
  media) y proporción de reportes arriba o abajo del estándar.
- **Desviación %** = (media real − estándar) / estándar × 100.
- **Impacto en costo** = (media real − estándar) × piezas / 60 × `costo_hora` del centro.
- **Cambio de la operación** = cambio de (preparación + ejecución × lote de referencia) al
  aplicar los tiempos propuestos; define el nivel de aprobación.

## 5. Sistema experto

Encadenamiento hacia adelante: en cada ciclo se arma la agenda con las reglas cuya condición
se cumple y se dispara la de mayor prioridad; las reglas agregan hechos (`INSUFICIENTE`,
`INESTABLE`, `CAMBIO`) que activan o bloquean a otras. Termina cuando ninguna regla aplica.

| Regla | Prioridad | Condición (SI) | Acción (ENTONCES) | Responsable |
|---|---|---|---|---|
| R01 | 100 | Menos de 3 reportes válidos | INFO: se mantiene el estándar y se sigue midiendo | PLANEADOR |
| R02 | 95 | Hay reportes anómalos | ALERTA por reporte, se excluye del cálculo | PLANEADOR |
| R03 | 90 | Coeficiente de variación > 25 % | ESCALAMIENTO: proceso inestable, estudio de tiempos; bloquea cambios | INGENIERO_PROCESOS |
| R04 | 80 | Desviación > +10 % y ≥ 67 % de reportes arriba | RECOMENDACIÓN: subir estándar a la mediana real | INGENIERO_PROCESOS |
| R05 | 80 | Desviación < −10 % y ≥ 67 % de reportes abajo | RECOMENDACIÓN: bajar estándar (capacidad oculta) | INGENIERO_PROCESOS |
| R06 | 75 | Preparación desviada más de ±20 % | RECOMENDACIÓN: ajustar preparación | INGENIERO_PROCESOS |
| R07 | 60 | Ejecución dentro de ±10 % | APROBACIÓN: estándar confirmado | Agente |
| R08 | 50 | Hay un cambio propuesto | Cambio ≤ 15 %: aprobación automática; ≤ 30 %: Ingeniero de procesos; > 30 %: escalar a Jefe de producción | Según el caso |
| R09 | 40 | Impacto en costo > $1,500 MXN | ESCALAMIENTO con el sobrecosto o ahorro | JEFE_PRODUCCION |

Los umbrales están en `parametros` dentro de `datos_tiempos_174578.json`.

## 6. Planeación

El planificador junta los cambios de cada hoja de ruta y arma una **propuesta de versión**:
versión + 1 en `BORRADOR`, creada por el agente, con el aprobador de mayor nivel que pidieron
sus cambios, y el Total Run Time actual contra el propuesto para un lote de referencia. Después
ordena el **plan de acciones**: primero revisar reportes anómalos, luego estudios de tiempos de
procesos inestables y al final crear y liberar las nuevas versiones, de mayor a menor nivel de
aprobación e impacto en costo.

## 7. Escenario de prueba

`datos_tiempos_174578.json` tiene 3 hojas de ruta (Gaming PC, Office PC, Workstation), 3 centros,
11 órdenes terminadas y sus 11 reportes ISA-95 (28 segmentos). Cada operación representa un caso:

| Operación | Caso | Reglas |
|---|---|---|
| Gaming PC · Etapa 1 Base | Ejecución correcta, preparación +67 %, un reporte con paro (OP-204) | R02, R06, R07, R08 |
| Gaming PC · Etapa 2 Energía | Sistemáticamente 20 % más rápida | R05, R08 |
| Gaming PC · Etapa 3 Gráficos | Sistemáticamente 36 % más lenta, sobrecosto | R04, R08, R09 |
| Office PC · Etapa 1 Base | Tiempos muy dispersos | R03 |
| Office PC · Etapa 2 Energía | 12 % más lenta, cambio pequeño | R04, R08 |
| Workstation · ambas | Un solo reporte | R01 |

## 8. Ejecución

```bash
pip install -r Rutas/174578-IARutas/requirements.txt

# Sin base de datos (cálculo de referencia en Python)
python Rutas/174578-IARutas/agente_tiempos_174578.py --modo local

# Contra Neo4j
export NEO4J_URI=bolt://localhost:7687 NEO4J_USERNAME=neo4j NEO4J_PASSWORD=...
python Rutas/174578-IARutas/agente_tiempos_174578.py --modo neo4j

# Pruebas (las de integración corren si existe NEO4J_URI)
python -m pytest Rutas/174578-IARutas -v
```

El workflow `.github/workflows/agente_tiempos_rutas_174578.yml` levanta Neo4j 5 como servicio,
corre las pruebas unitarias y de integración (incluida la que verifica que Cypher da lo mismo que
el cálculo en Python), ejecuta el agente, publica el reporte en el resumen del job y sube las
evidencias como artefacto.

## 9. Archivos

| Archivo | Contenido |
|---|---|
| `agente_tiempos_174578.py` | Agente: lectura ISA-95, conector Neo4j, sistema experto, planificador y reporte |
| `consultas_174578.cypher` | Consultas Cypher para Neo4j Browser |
| `datos_tiempos_174578.json` | Escenario de prueba y parámetros |
| `test_agente_tiempos_174578.py` | 17 pruebas unitarias y 3 de integración con Neo4j |
| `evidencias/` | Reporte y JSON de la ejecución local, y `ejecucion_github_actions.md` con la corrida contra Neo4j |

## 10. Supuestos y limitaciones

- El tiempo de ejecución estándar es por pieza; la preparación se cuenta una vez por orden.
- La preparación real viene en `SegmentData` con ID `SetupTimeMin`; si no viene, se toma 0.
- Los reportes se toman como de un solo centro por segmento (`EquipmentActual`).
- El agente **propone** la versión nueva; crearla y liberarla en PostgreSQL sigue el flujo de
  aprobación de la hoja de ruta (172122 / 178218).
