# Evidencia de ejecución en GitHub Actions (174578)

| | |
|---|---|
| Workflow | `.github/workflows/agente_tiempos_rutas_174578.yml` (Agente Tiempos Rutas 174578) |
| Ejecución | https://github.com/manueldtrejo174578/ERP-simulator/actions/runs/46560976067 |
| Disparador | push a `feature/174578` (commit `766ab33`) |
| Resultado | **Success** (44 s) |
| Servicio | Neo4j 5 en contenedor |
| Artefacto | `evidencias-agente-tiempos-174578` (reporte y JSON en modo `neo4j`) |

## Pasos

1. Levanta Neo4j 5 y espera su health check.
2. `pytest`: 17 pruebas unitarias y 3 de integración contra Neo4j
   (Cypher da lo mismo que el cálculo en Python, guardado de decisiones y propuestas,
   carga idempotente).
3. Ejecuta el agente en modo `neo4j` y publica el reporte en el *Summary* del job.
4. Sube las evidencias como artefacto.

## Resultado en Neo4j

El reporte del *Summary* coincide con `reporte_174578_local.md` (mismas desviaciones,
reglas disparadas y propuestas). Nodos que dejó el agente en el grafo:

| Etiqueta | Nodos |
|---|---|
| CentroTrabajo | 3 |
| HojaRuta | 3 |
| Operacion | 7 |
| OrdenProduccion | 11 |
| ReporteEjecucion | 28 |
| DecisionTiempo | 14 |
| PropuestaVersion | 2 |

Resumen de decisiones: ALERTA 1, RECOMENDACION 4, APROBACION 4, ESCALAMIENTO 3, INFO 2.
