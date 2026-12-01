// =====================================================================
//  Agente de Desviación de Tiempos Reales vs Estándar (174578)
//  Consultas Cypher del Knowledge Graph. Todos los nodos llevan
//  modulo: 'RUTAS_TIEMPOS_174578' para no tocar datos de otros equipos.
//  El agente (agente_tiempos_174578.py) ejecuta estas mismas consultas
//  con parámetros; aquí están listas para Neo4j Browser.
// =====================================================================

:param modulo => 'RUTAS_TIEMPOS_174578';
:param alto => 2.0;
:param bajo => 0.5;

// ---------------------------------------------------------------------
// 1. Esquema: restricciones de unicidad
// ---------------------------------------------------------------------
CREATE CONSTRAINT op_tiempos_174578 IF NOT EXISTS
FOR (o:Operacion) REQUIRE (o.id, o.modulo) IS UNIQUE;
CREATE CONSTRAINT rep_tiempos_174578 IF NOT EXISTS
FOR (r:ReporteEjecucion) REQUIRE (r.id, r.modulo) IS UNIQUE;

// ---------------------------------------------------------------------
// 2. Modelo del grafo
//   (:OrdenProduccion)-[:USA_RUTA]->(:HojaRuta)-[:TIENE_OPERACION]->(:Operacion)
//   (:Operacion)-[:SIGUIENTE]->(:Operacion)
//   (:Operacion)-[:SE_REALIZA_EN]->(:CentroTrabajo)
//   (:ReporteEjecucion)-[:REPORTA]->(:Operacion)
//   (:ReporteEjecucion)-[:DE_ORDEN]->(:OrdenProduccion)
//   (:DecisionTiempo)-[:SOBRE]->(:Operacion)
//   (:PropuestaVersion)-[:VERSION_DE]->(:HojaRuta)
//   (:PropuestaVersion)-[:CAMBIA {campo, actual, propuesto}]->(:Operacion)
// ---------------------------------------------------------------------

// ---------------------------------------------------------------------
// 3. Tiempo real por pieza de cada reporte y su factor contra el estándar
// ---------------------------------------------------------------------
MATCH (r:ReporteEjecucion {modulo: $modulo})-[:REPORTA]->(op:Operacion),
      (r)-[:DE_ORDEN]->(o:OrdenProduccion)
WITH op, o, r, r.ejec_real_min / r.cantidad AS min_por_pieza
RETURN op.id AS operacion, o.folio AS folio, r.cantidad AS piezas,
       round(min_por_pieza, 2) AS real_min_pieza,
       op.tiempo_ejecucion_min AS std_min_pieza,
       round(min_por_pieza / op.tiempo_ejecucion_min, 2) AS factor
ORDER BY operacion, folio;

// ---------------------------------------------------------------------
// 4. Reportes anómalos (paros o errores de captura): factor > 2 o < 0.5
// ---------------------------------------------------------------------
MATCH (r:ReporteEjecucion {modulo: $modulo})-[:REPORTA]->(op:Operacion),
      (r)-[:DE_ORDEN]->(o:OrdenProduccion)
WITH op, o, (r.ejec_real_min / r.cantidad) / op.tiempo_ejecucion_min AS factor
WHERE factor > $alto OR factor < $bajo
RETURN op.id AS operacion, o.folio AS folio, round(factor, 2) AS factor;

// ---------------------------------------------------------------------
// 5. Desviación por operación (solo reportes válidos)
// ---------------------------------------------------------------------
MATCH (h:HojaRuta {modulo: $modulo})-[:TIENE_OPERACION]->(op:Operacion)-[:SE_REALIZA_EN]->(ct:CentroTrabajo)
MATCH (r:ReporteEjecucion)-[:REPORTA]->(op)
WITH h, op, ct, r, (r.ejec_real_min / r.cantidad) AS u
WHERE u / op.tiempo_ejecucion_min <= $alto AND u / op.tiempo_ejecucion_min >= $bajo
WITH h, op, ct, collect(u) AS us, avg(u) AS media, stDevP(u) AS sd,
     percentileCont(u, 0.5) AS mediana, sum(r.cantidad) AS piezas,
     percentileCont(r.prep_real_min, 0.5) AS prep_mediana
RETURN h.numero AS hoja_ruta, op.secuencia AS secuencia, op.etapa AS etapa, ct.codigo AS centro,
       size(us) AS n_validos,
       op.tiempo_ejecucion_min AS std_min_pieza, round(media, 2) AS real_min_pieza,
       round(100 * (media - op.tiempo_ejecucion_min) / op.tiempo_ejecucion_min, 1) AS desviacion_pct,
       round(100 * sd / media, 1) AS cv_pct,
       round(mediana, 2) AS mediana_min_pieza,
       op.tiempo_preparacion_min AS std_prep, prep_mediana AS real_prep,
       round((media - op.tiempo_ejecucion_min) * piezas / 60 * ct.costo_hora, 2) AS impacto_costo
ORDER BY hoja_ruta, secuencia;

// ---------------------------------------------------------------------
// 6. Decisiones que tomó el agente, por operación
// ---------------------------------------------------------------------
MATCH (d:DecisionTiempo {modulo: $modulo})-[:SOBRE]->(op:Operacion)
RETURN op.id AS operacion, d.regla AS regla, d.tipo AS tipo, d.responsable AS responsable, d.mensaje AS mensaje
ORDER BY operacion, regla;

// ---------------------------------------------------------------------
// 7. Propuestas de nueva versión y sus cambios
// ---------------------------------------------------------------------
MATCH (p:PropuestaVersion {modulo: $modulo})-[:VERSION_DE]->(h:HojaRuta)
MATCH (p)-[c:CAMBIA]->(op:Operacion)
RETURN h.numero AS hoja_ruta, h.version AS version_actual, p.version AS version_propuesta,
       p.aprobador_requerido AS aprobador, op.id AS operacion, c.campo AS campo,
       c.actual AS actual, c.propuesto AS propuesto;

// ---------------------------------------------------------------------
// 8. Órdenes afectadas: órdenes que usan una ruta con propuesta pendiente
// ---------------------------------------------------------------------
MATCH (p:PropuestaVersion {modulo: $modulo})-[:VERSION_DE]->(h:HojaRuta)<-[:USA_RUTA]-(o:OrdenProduccion)
RETURN h.numero AS hoja_ruta, collect(o.folio) AS ordenes_con_version_actual;

// ---------------------------------------------------------------------
// 9. Limpieza del módulo (solo datos de este agente)
// ---------------------------------------------------------------------
// MATCH (n {modulo: $modulo}) DETACH DELETE n;
