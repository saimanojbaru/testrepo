package com.pricewishlist.domain

sealed interface Decision {
    object None : Decision
    object NeedsVerification : Decision
    data class NewLow(val price: Double) : Decision
    data class TargetHit(val price: Double) : Decision
}

/** A reading below this fraction of the previous price (a drop of more than 70%) is suspect. */
private const val VERIFICATION_FLOOR_RATIO = 0.30

fun decide(
    newPrice: Double,
    previous: Double?,
    lowest: Double?,
    target: Double?,
    lastAlerted: Double?,
): Decision {
    if (previous != null && newPrice < previous * VERIFICATION_FLOOR_RATIO) return Decision.NeedsVerification
    val belowLastAlert = lastAlerted == null || newPrice < lastAlerted
    if (lowest != null && newPrice < lowest && belowLastAlert) return Decision.NewLow(newPrice)
    if (target != null && newPrice <= target && belowLastAlert) return Decision.TargetHit(newPrice)
    return Decision.None
}
