// =====================================================================
//  Consultas Cypher - Agente de Capacidad y Cuellos de Botella (174578)
//  Todos los nodos del agente llevan la propiedad modulo: 'RUTAS_174578'
//  para no mezclarse con los datos de otros equipos en la misma base.
//  Para probarlas en Neo4j Browser, primero ejecuta el agente en modo
//  neo4j para que cargue el grafo.
// =====================================================================

// ---------------------------------------------------------------------
// 1. Ver el grafo completo del agente
// ---------------------------------------------------------------------
MATCH (n {modulo: 'RUTAS_174578'})-[r]->(m)
RETURN n, r, m;

// ---------------------------------------------------------------------
// 2. Secuencia de operaciones de cada hoja de ruta (relación SIGUIENTE)
// ---------------------------------------------------------------------
MATCH (h:HojaRuta {modulo: 'RUTAS_174578'})-[:TIENE_OPERACION]->(o:Operacion)
      -[:SE_REALIZA_EN]->(ct:CentroTrabajo)
RETURN h.numero AS ruta, o.secuencia AS secuencia, o.etapa AS etapa,
       ct.codigo AS centro, o.tiempo_preparacion_min AS prep_min,
       o.tiempo_ejecucion_min AS ejec_min
ORDER BY ruta, secuencia;

// ---------------------------------------------------------------------
// 3. Carga por centro de trabajo (horas pedidas por órdenes activas)
//    Es la misma consulta que usa el agente (CYPHER_CARGA)
// ---------------------------------------------------------------------
MATCH (o:OrdenProduccion {modulo: 'RUTAS_174578'})-[:USA_RUTA]->(:HojaRuta)
      -[:TIENE_OPERACION]->(op:Operacion)-[:SE_REALIZA_EN]->(ct:CentroTrabajo)
WHERE o.estatus IN ['PLANIFICADA', 'LIBERADA']
RETURN ct.codigo AS centro,
       round(sum((op.tiempo_preparacion_min + op.tiempo_ejecucion_min * o.cantidad) / 60.0), 2) AS carga_horas,
       ct.capacidad_horas_dia * 5 AS capacidad_horas_semana,
       round(100 * sum((op.tiempo_preparacion_min + op.tiempo_ejecucion_min * o.cantidad) / 60.0)
             / (ct.capacidad_horas_dia * 5), 1) AS utilizacion_pct
ORDER BY utilizacion_pct DESC;

// ---------------------------------------------------------------------
// 4. Cuello de botella (centro con mayor utilización)
// ---------------------------------------------------------------------
MATCH (o:OrdenProduccion {modulo: 'RUTAS_174578'})-[:USA_RUTA]->(:HojaRuta)
      -[:TIENE_OPERACION]->(op:Operacion)-[:SE_REALIZA_EN]->(ct:CentroTrabajo)
WHERE o.estatus IN ['PLANIFICADA', 'LIBERADA']
WITH ct, sum((op.tiempo_preparacion_min + op.tiempo_ejecucion_min * o.cantidad) / 60.0) AS carga
RETURN ct.codigo AS cuello_de_botella, round(100 * carga / (ct.capacidad_horas_dia * 5), 1) AS utilizacion_pct
ORDER BY utilizacion_pct DESC
LIMIT 1;

// ---------------------------------------------------------------------
// 5. Centros sobrecargados que tienen un alterno disponible
// ---------------------------------------------------------------------
MATCH (o:OrdenProduccion {modulo: 'RUTAS_174578'})-[:USA_RUTA]->(:HojaRuta)
      -[:TIENE_OPERACION]->(op:Operacion)-[:SE_REALIZA_EN]->(ct:CentroTrabajo)
WHERE o.estatus IN ['PLANIFICADA', 'LIBERADA']
WITH ct, sum((op.tiempo_preparacion_min + op.tiempo_ejecucion_min * o.cantidad) / 60.0) AS carga
WHERE carga > ct.capacidad_horas_dia * 5
MATCH (ct)-[:TIENE_ALTERNO]->(alt:CentroTrabajo)
RETURN ct.codigo AS sobrecargado, round(carga - ct.capacidad_horas_dia * 5, 2) AS exceso_horas,
       alt.codigo AS alterno, alt.capacidad_horas_dia * 5 AS capacidad_alterno;

// ---------------------------------------------------------------------
// 6. Impacto: qué órdenes y productos pasan por el cuello de botella
// ---------------------------------------------------------------------
MATCH (o:OrdenProduccion {modulo: 'RUTAS_174578'})-[:USA_RUTA]->(h:HojaRuta)
      -[:TIENE_OPERACION]->(op:Operacion)-[:SE_REALIZA_EN]->(ct:CentroTrabajo {codigo: 'CT-ENS-01'})
WHERE o.estatus IN ['PLANIFICADA', 'LIBERADA']
RETURN o.folio AS orden, o.estatus AS estatus, h.material AS producto, op.etapa AS etapa,
       round((op.tiempo_preparacion_min + op.tiempo_ejecucion_min * o.cantidad) / 60.0, 2) AS horas
ORDER BY horas DESC;

// ---------------------------------------------------------------------
// 7. Recomendaciones y escalamientos que dejó el agente
// ---------------------------------------------------------------------
MATCH (r:RecomendacionCapacidad {modulo: 'RUTAS_174578'})
OPTIONAL MATCH (r)-[:SOBRE]->(x)
RETURN r.regla AS regla, r.tipo AS tipo, r.severidad AS severidad,
       coalesce(x.codigo, x.folio) AS objetivo, r.responsable AS responsable, r.mensaje AS mensaje
ORDER BY regla;

// ---------------------------------------------------------------------
// 8. Limpiar solo los datos del agente (no borra nada de otros equipos)
// ---------------------------------------------------------------------
// MATCH (n {modulo: 'RUTAS_174578'}) DETACH DELETE n;
