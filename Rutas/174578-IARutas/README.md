# Agente de Capacidad y Cuellos de Botella en Rutas (174578)

Módulo **Rutas** del ERP-simulator (*TechAssembly S.A.*).

| | |
|---|---|
| Matrícula | 174578 |
| Tema asignado | Rutas (hojas de ruta) |
| Rama | `feature/174578` |
| Tecnologías | Python, Neo4j, Cypher, Knowledge Graph, sistema experto, planeación, GitHub Actions |

## 1. Problema

Una hoja de ruta indica en qué **centro de trabajo** se hace cada etapa y cuánto tarda
(`tiempo_preparacion_min`, `tiempo_ejecucion_min`, `dias_espera` en `Rutas/Scheme.sql`).
Cuando se liberan varias órdenes de producción a la vez, varias rutas compiten por los
mismos centros. El ERP valida cada ruta por separado, pero **no avisa si un centro queda
sobrecargado**, ni si una orden cabe en las fechas que se le dieron. El problema aparece
hasta que la planta se retrasa.

## 2. Objetivo

Antes de liberar o ejecutar las órdenes, el agente:

1. Calcula la carga de cada centro de trabajo en el horizonte de planeación.
2. Detecta el **cuello de botella** y los centros sobrecargados o subutilizados.
3. Propone un plan: mover etapas a un **centro alterno** con capacidad libre.
4. Revisa si cada orden cabe en su horizonte (`fecha_inicio` a `fecha_fin`).
5. Emite **alertas, recomendaciones, aprobaciones y escalamientos** al `JEFE_PRODUCCION`.

No se repite con los otros agentes de la carpeta: 178920 orquesta la creación, validación y
liberación de la hoja de ruta, y 182735 implementa las reglas de `Rutas.md` y sus pruebas.
Este agente trabaja **después**, con varias órdenes a la vez, sobre la capacidad de la planta.

## 3. Arquitectura

```mermaid
flowchart LR
    D[datos_rutas_174578.json<br/>rutas, centros, órdenes] --> K[(Neo4j<br/>Knowledge Graph)]
    K -->|Cypher: horas por centro| H[Hechos]
    H --> SE[Sistema experto<br/>reglas R1 a R8]
    H --> P[Planificador<br/>reasignación a alternos]
    P --> SE
    SE --> A[Alertas, recomendaciones,<br/>aprobaciones, escalamientos]
    A --> K
    A --> E[evidencias/<br/>reporte .md y .json]
```

### Modelo del grafo

```mermaid
graph LR
    OP[OrdenProduccion] -->|USA_RUTA| HR[HojaRuta]
    HR -->|TIENE_OPERACION| O1[Operacion]
    O1 -->|SIGUIENTE| O2[Operacion]
    O1 -->|SE_REALIZA_EN| CT[CentroTrabajo]
    CT -->|TIENE_ALTERNO| CT2[CentroTrabajo]
    R[RecomendacionCapacidad] -->|SOBRE| CT
    R -->|SOBRE| OP
```

Los nombres de nodos y propiedades vienen de las tablas `hoja_ruta`, `hoja_ruta_operacion`,
`centro_trabajo` y `orden_produccion` de `Rutas/Scheme.sql`. Todos los nodos llevan
`modulo: 'RUTAS_174578'`, así que el agente solo borra y recrea sus propios datos si la base
de Neo4j se comparte con otros equipos.

## 4. Cálculos

- **Horas que una orden le pide a un centro** = (preparación + ejecución × cantidad) / 60.
- **Capacidad del centro** = `capacidad_horas_dia` × días hábiles del horizonte.
- **Utilización** = carga / capacidad × 100.
- **Tiempo de flujo de una orden** (días hábiles), con transferencia unitaria: la primera
  pieza recorre todas las etapas y las demás salen al ritmo de la etapa más lenta, más los
  días de espera. No considera la competencia con otras órdenes; esa la cubre el cálculo de
  carga.

## 5. Sistema experto (reglas)

| Regla | Condición (SI) | Acción (ENTONCES) | Responsable |
|---|---|---|---|
| R1 | Centro con mayor utilización | Alerta de cuello de botella | — |
| R2 | Utilización > 100 % | Alerta crítica con horas de exceso | — |
| R3 | Centro crítico con alterno libre | Recomendar mover la etapa al alterno | — |
| R4 | Orden reasignada PLANIFICADA / LIBERADA | Aprobación automática / pedir aprobación | Agente / JEFE_PRODUCCION |
| R5 | Sigue > 100 % después del plan | Escalar: horas extra o reprogramar | JEFE_PRODUCCION |
| R6 | Utilización entre 85 % y 100 % | Alerta de margen bajo | — |
| R7 | Utilización < 40 % | Recomendar adelantar órdenes | — |
| R8 | Tiempo de flujo > días disponibles | Escalar y sugerir nueva `fecha_fin` | JEFE_PRODUCCION |

Los umbrales (100 %, 85 %, 40 %) se cambian en `datos_rutas_174578.json`.

### Planeación (reasignación)

Para cada centro crítico, el exceso es carga − capacidad. Se busca **una** orden cuyo
tiempo cubra todo el exceso y que quepa en el alterno, prefiriendo las PLANIFICADAS (no
necesitan aprobación) y luego la más pequeña. Si ninguna alcanza, se mueven órdenes de mayor
a menor mientras quepan. Después se recalcula la carga y se vuelven a aplicar las reglas.

## 6. Archivos

| Archivo | Contenido |
|---|---|
| `agente_capacidad_174578.py` | Agente: carga del grafo, consultas Cypher, reglas, planificador y reporte |
| `datos_rutas_174578.json` | Escenario: 4 centros, 2 hojas de ruta, 4 órdenes (una cancelada) |
| `consultas_174578.cypher` | Consultas para revisar el grafo en Neo4j Browser |
| `test_agente_capacidad_174578.py` | 22 pruebas (21 locales + 1 que compara Neo4j contra el modo local) |
| `evidencias/` | Reporte y resultado de la ejecución |
| `../../.github/workflows/agente_capacidad_rutas_174578.yml` | CI con un contenedor de Neo4j |

## 7. Cómo ejecutarlo

```bash
pip install -r Rutas/174578-IARutas/requirements.txt

# Sin base de datos
python Rutas/174578-IARutas/agente_capacidad_174578.py --modo local

# Con Neo4j (local, Aura o el contenedor del workflow)
export NEO4J_URI=bolt://localhost:7687 NEO4J_USERNAME=neo4j NEO4J_PASSWORD=...
python Rutas/174578-IARutas/agente_capacidad_174578.py --modo neo4j

# Pruebas
python -m pytest Rutas/174578-IARutas -v --rootdir Rutas/174578-IARutas
```

## 8. Resultado con el escenario incluido

- **Cuello de botella:** `CT-ENS-01` (Ensamble base) al **123.5 %**: 49.42 h de 40 h.
- **Plan:** mover la Etapa 1 de `OP-102` (11.42 h, PLANIFICADA, aprobación automática) al
  alterno `CT-ENS-02`. `CT-ENS-01` baja a 95 %, y `CT-ENS-02` queda en 57 %.
- **Alertas de margen bajo:** `CT-ENS-01` (95 %) y `CT-GRA-01` (92 %, sin alterno).
- **Escalamiento:** `OP-103` necesita 1.33 días hábiles y tiene 1. Se sugiere mover
  `fecha_fin` al 2026-12-11.
- `OP-104` está CANCELADA y no cuenta en la carga.

El detalle está en `evidencias/reporte_174578.md`. En GitHub Actions, la ejecución contra
Neo4j queda en el resumen del job y en el artefacto `evidencias-agente-capacidad-174578`.

## 9. Limitaciones

- La carga se reparte en todo el horizonte; no se programa hora por hora (eso sería un
  *scheduling* detallado).
- El tiempo de flujo supone que la orden tiene el centro disponible para ella sola.
- Los datos del escenario son de prueba; los tiempos de la Gaming PC salen del JSON ISA-95
  del equipo. Las capacidades de los centros son supuestos.
