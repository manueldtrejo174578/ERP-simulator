# Agente de Desviación de Tiempos Reales vs Estándar (174578) — modo `local`

Periodo analizado: 2026-11-09 a 2026-11-27 · segmentos ISA-95 procesados: 28

## Tiempos por operación

| Operación | Centro | Estándar min/pza | Real min/pza | Desv. | CV | Prep. std→real | Válidos/Total | Impacto $ | Reglas |
|---|---|---|---|---|---|---|---|---|---|
| RUTA-GAMING-PC-v1-1 (Etapa_1_Base) | CT-ENS-01 | 30.0 | 30.29 | +1.0 % | 2.6 % | 15.0→25.0 | 5/6 | 42.63 | R02, R06, R07, R08 |
| RUTA-GAMING-PC-v1-2 (Etapa_2_Energia) | CT-ENE-01 | 20.0 | 16.08 | -19.6 % | 2.1 % | 10.0→10.0 | 6/6 | -539.00 | R05, R08 |
| RUTA-GAMING-PC-v1-3 (Etapa_3_Graficos) | CT-GRA-01 | 25.0 | 34.13 | +36.5 % | 1.6 % | 10.0→10.5 | 6/6 | 1,841.22 | R04, R08, R09 |
| RUTA-OFFICE-PC-v1-1 (Etapa_1_Base) | CT-ENS-01 | 20.0 | 22.0 | +10.0 % | 25.9 % | 10.0→10.0 | 4/4 | 390.00 | R03 |
| RUTA-OFFICE-PC-v1-2 (Etapa_2_Energia) | CT-ENE-01 | 12.0 | 13.45 | +12.1 % | 0.7 % | 5.0→5.0 | 4/4 | 235.62 | R04, R08 |
| RUTA-WORKSTATION-v1-1 (Etapa_1_Base) | CT-ENS-01 | 40.0 | 48.0 | +20.0 % | 0.0 % | 15.0→15.0 | 1/1 | 120.00 | R01 |
| RUTA-WORKSTATION-v1-2 (Etapa_3_Graficos) | CT-GRA-01 | 35.0 | 43.8 | +25.1 % | 0.0 % | 15.0→16.0 | 1/1 | 161.33 | R01 |

## Decisiones del sistema experto

| Tipo | Severidad | Operación | Regla | Responsable | Mensaje |
|---|---|---|---|---|---|
| ALERTA | MEDIA | RUTA-GAMING-PC-v1-1 | R02 | PLANEADOR | Reporte anómalo de OP-204: 93.0 min/pieza (3.1x el estándar). Se excluye del cálculo; verificar paro o captura. |
| RECOMENDACION | MEDIA | RUTA-GAMING-PC-v1-1 | R06 | INGENIERO_PROCESOS | Preparación desviada +66.7 % (25.0 vs 15.0 min). Ajustar la preparación a 25.0 min o revisar el cambio de modelo. |
| APROBACION | INFO | RUTA-GAMING-PC-v1-1 | R07 | AGENTE_TIEMPOS_174578 | Estándar confirmado: desviación +1.0 % dentro de ±10 %. |
| APROBACION | INFO | RUTA-GAMING-PC-v1-1 | R08 | AGENTE_TIEMPOS_174578 | La operación cambia +3.2 % (preparación + ejecución de un lote de 10 piezas), ≤ 15 %: aprobado automáticamente para la nueva versión en BORRADOR. |
| RECOMENDACION | MEDIA | RUTA-GAMING-PC-v1-2 | R05 | INGENIERO_PROCESOS | Desviación sistemática rápida: -19.6 % (16.08 vs 20.0 min/pieza). Hay capacidad oculta; bajar el estándar a 16.0 min/pieza. |
| APROBACION | MEDIA | RUTA-GAMING-PC-v1-2 | R08 | INGENIERO_PROCESOS | La operación cambia -19.0 % (preparación + ejecución de un lote de 10 piezas): requiere aprobación del Ingeniero de procesos. |
| RECOMENDACION | ALTA | RUTA-GAMING-PC-v1-3 | R04 | INGENIERO_PROCESOS | Desviación sistemática lenta: +36.5 % (34.13 vs 25.0 min/pieza). Subir el estándar de ejecución a 34.0 min/pieza. |
| ESCALAMIENTO | ALTA | RUTA-GAMING-PC-v1-3 | R08 | JEFE_PRODUCCION | La operación cambia +34.6 % (preparación + ejecución de un lote de 10 piezas), > 30 %: escalar al Jefe de producción. |
| ESCALAMIENTO | ALTA | RUTA-GAMING-PC-v1-3 | R09 | JEFE_PRODUCCION | Impacto en el periodo: sobrecosto de $1,841.22 MXN (umbral $1,500). |
| ESCALAMIENTO | ALTA | RUTA-OFFICE-PC-v1-1 | R03 | INGENIERO_PROCESOS | Proceso inestable: variación 25.9 % (máx. 25 %). No se ajusta el estándar; hacer estudio de tiempos y estandarizar el método. |
| RECOMENDACION | ALTA | RUTA-OFFICE-PC-v1-2 | R04 | INGENIERO_PROCESOS | Desviación sistemática lenta: +12.1 % (13.45 vs 12.0 min/pieza). Subir el estándar de ejecución a 13.5 min/pieza. |
| APROBACION | INFO | RUTA-OFFICE-PC-v1-2 | R08 | AGENTE_TIEMPOS_174578 | La operación cambia +12.0 % (preparación + ejecución de un lote de 10 piezas), ≤ 15 %: aprobado automáticamente para la nueva versión en BORRADOR. |
| INFO | INFO | RUTA-WORKSTATION-v1-1 | R01 | PLANEADOR | Solo 1 reporte(s) válido(s); se necesitan 3. Se mantiene el estándar y se sigue recolectando. |
| INFO | INFO | RUTA-WORKSTATION-v1-2 | R01 | PLANEADOR | Solo 1 reporte(s) válido(s); se necesitan 3. Se mantiene el estándar y se sigue recolectando. |

## Propuestas de nueva versión de hoja de ruta

### RUTA-GAMING-PC v1 → v2 (BORRADOR)
- Aprobador requerido: **JEFE_PRODUCCION**
- Total Run Time (lote 10): 785.0 → 845.0 min (+7.6 %)
- RUTA-GAMING-PC-v1-1 · tiempo_preparacion_min: 15.0 → 25.0 (+66.7 %)
- RUTA-GAMING-PC-v1-2 · tiempo_ejecucion_min: 20.0 → 16.0 (-20.0 %)
- RUTA-GAMING-PC-v1-3 · tiempo_ejecucion_min: 25.0 → 34.0 (+36.0 %)

### RUTA-OFFICE-PC v1 → v2 (BORRADOR)
- Aprobador requerido: **AGENTE_TIEMPOS_174578**
- Total Run Time (lote 10): 335.0 → 350.0 min (+4.5 %)
- RUTA-OFFICE-PC-v1-2 · tiempo_ejecucion_min: 12.0 → 13.5 (+12.5 %)

## Plan de acciones

1. Revisar 1 reporte(s) anómalo(s) con el Planeador antes de usarlos.
2. Estudio de tiempos en RUTA-OFFICE-PC-v1-1 (proceso inestable) con el Ingeniero de procesos.
3. Crear RUTA-GAMING-PC v2 en BORRADOR (3 cambio(s), Total Run Time 785.0 → 845.0 min para lote de 10); liberar con JEFE_PRODUCCION. La versión vigente no se modifica (RN-13) y las órdenes ya liberadas conservan su ruta (F3).
4. Crear RUTA-OFFICE-PC v2 en BORRADOR (1 cambio(s), Total Run Time 335.0 → 350.0 min para lote de 10); liberar con aprobación automática. La versión vigente no se modifica (RN-13) y las órdenes ya liberadas conservan su ruta (F3).

## Resumen

ALERTA: 1, RECOMENDACION: 4, APROBACION: 4, ESCALAMIENTO: 3, INFO: 2
