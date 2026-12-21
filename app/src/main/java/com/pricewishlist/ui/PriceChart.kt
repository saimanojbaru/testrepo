package com.pricewishlist.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import com.pricewishlist.data.PricePoint

private const val FLAT_RANGE_PADDING = 1.0

/** (timestamp, price) pairs in time order; failed checks (null price) never reach the chart. */
fun chartPoints(history: List<PricePoint>): List<Pair<Long, Double>> =
    history.mapNotNull { p -> p.price?.let { p.timestamp to it } }.sortedBy { it.first }

@Composable
fun PriceChart(history: List<PricePoint>, modifier: Modifier = Modifier) {
    val points = chartPoints(history)
    val lineColor = MaterialTheme.colorScheme.primary
    val dotColor = MaterialTheme.colorScheme.tertiary
    Canvas(
        modifier = modifier
            .fillMaxWidth()
            .height(180.dp)
            .padding(8.dp)
            .semantics { contentDescription = "Price history chart with ${points.size} readings" },
    ) {
        if (points.isEmpty()) return@Canvas
        val minT = points.first().first
        val spanT = (points.last().first - minT).coerceAtLeast(1L).toDouble()
        val minP = points.minOf { it.second }
        val spanP = (points.maxOf { it.second } - minP).takeIf { it > 0 } ?: FLAT_RANGE_PADDING
        fun at(p: Pair<Long, Double>) = Offset(
            x = if (points.size == 1) size.width / 2 else ((p.first - minT) / spanT * size.width).toFloat(),
            y = (size.height - ((p.second - minP) / spanP * size.height)).toFloat(),
        )
        val path = Path()
        points.forEachIndexed { i, p -> at(p).let { if (i == 0) path.moveTo(it.x, it.y) else path.lineTo(it.x, it.y) } }
        drawPath(path, lineColor, style = Stroke(width = 4.dp.toPx()))
        points.forEach { drawCircle(dotColor, radius = 4.dp.toPx(), center = at(it)) }
    }
}
