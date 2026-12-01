# Reporte del Agente de Capacidad y Cuellos de Botella en Rutas (174578)

- Generado: 2026-11-30T18:28:30  
- Modo: **local**  
- Horizonte: 2026-12-07 a 2026-12-11 (5 días hábiles)

## Carga inicial por centro de trabajo

| Centro | Capacidad (h) | Carga (h) | Utilización | Estado |
|---|---:|---:|---:|---|
| CT-ENE-01 | 40.0 | 32.92 | 82.3 % | OK |
| CT-ENS-01 | 40.0 | 49.42 | 123.5 % | CRITICO |
| CT-ENS-02 | 20.0 | 0.0 | 0.0 % | SUBUTILIZADO |
| CT-GRA-01 | 27.5 | 25.33 | 92.1 % | ALERTA |

## Carga con el plan propuesto

| Centro | Capacidad (h) | Carga (h) | Utilización | Estado |
|---|---:|---:|---:|---|
| CT-ENE-01 | 40.0 | 32.92 | 82.3 % | OK |
| CT-ENS-01 | 40.0 | 38.0 | 95.0 % | ALERTA |
| CT-ENS-02 | 20.0 | 11.42 | 57.1 % | OK |
| CT-GRA-01 | 27.5 | 25.33 | 92.1 % | ALERTA |

## Reasignaciones propuestas

| Orden | Etapa | De | A | Horas | Aprobación |
|---|---|---|---|---:|---|
| OP-102 | Etapa_1_Base | CT-ENS-01 | CT-ENS-02 | 11.42 | AUTOMATICA |

## Órdenes contra su horizonte

| Orden | Estatus | Cantidad | Días disponibles | Tiempo de flujo (días) | ¿Cumple? |
|---|---|---:|---:|---:|---|
| OP-101 | LIBERADA | 20 | 5 | 4.14 | Sí |
| OP-102 | PLANIFICADA | 15 | 5 | 2.93 | Sí |
| OP-103 | PLANIFICADA | 5 | 1 | 1.33 | No |

## Acciones del agente

| Regla | Tipo | Severidad | Objetivo | Responsable | Mensaje |
|---|---|---|---|---|---|
| R1 | ALERTA | ALTA | CT-ENS-01 | - | Cuello de botella: CT-ENS-01 (Ensamble base - Linea 1) al 123.5 % (49.42 h de 40.0 h). |
| R2 | ALERTA | CRITICO | CT-ENS-01 | - | Sobrecarga de 9.42 h (123.5 %). |
| R3 | RECOMENDACION | ALTA | OP-102 | - | Mover Etapa_1_Base de OP-102 (11.42 h) de CT-ENS-01 a su alterno CT-ENS-02. |
| R4 | APROBACION | MEDIA | OP-102 | AGENTE | Reasignación aprobada automáticamente: la orden está PLANIFICADA. |
| R6 | ALERTA | MEDIA | CT-ENS-01 | - | Margen bajo: 95.0 %, quedan 2.0 h libres. No aceptar más órdenes en este centro sin revisar. |
| R6 | ALERTA | MEDIA | CT-GRA-01 | - | Margen bajo: 92.1 %, quedan 2.17 h libres. No tiene centro alterno. No aceptar más órdenes en este centro sin revisar. |
| R8 | ESCALAMIENTO | ALTA | OP-103 | JEFE_PRODUCCION | Necesita 1.33 días hábiles y tiene 1. Sugerencia: mover fecha_fin a 2026-12-11 o dividir el lote. |
