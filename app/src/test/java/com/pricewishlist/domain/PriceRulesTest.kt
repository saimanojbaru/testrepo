package com.pricewishlist.domain

import org.junit.Assert.assertEquals
import org.junit.Test

class PriceRulesTest {
    @Test fun firstEverReadingNoTargetIsNone() {
        assertEquals(Decision.None, decide(1000.0, null, null, null, null))
    }

    @Test fun firstReadingMeetingTargetIsTargetHit() {
        assertEquals(Decision.TargetHit(800.0), decide(800.0, null, null, 900.0, null))
    }

    @Test fun newStrictLowIsNewLow() {
        assertEquals(Decision.NewLow(900.0), decide(900.0, 1000.0, 1000.0, null, null))
    }

    @Test fun equalToLowIsNone() {
        assertEquals(Decision.None, decide(900.0, 900.0, 900.0, null, 900.0))
    }

    @Test fun returningToPastLowAfterRiseIsNone() {
        assertEquals(Decision.None, decide(900.0, 1100.0, 900.0, null, 900.0))
    }

    @Test fun dropOverSeventyPercentNeedsVerification() {
        assertEquals(Decision.NeedsVerification, decide(250.0, 1000.0, 1000.0, 300.0, null))
    }

    @Test fun dropOfExactlySeventyPercentIsNotVerification() {
        assertEquals(Decision.NewLow(300.0), decide(300.0, 1000.0, 1000.0, null, null))
    }

    @Test fun targetHitWhenNotAlerted() {
        assertEquals(Decision.TargetHit(800.0), decide(800.0, 800.0, 700.0, 800.0, null))
    }

    @Test fun targetAlreadyAlertedAtSamePriceIsNone() {
        assertEquals(Decision.None, decide(800.0, 800.0, 700.0, 800.0, 800.0))
    }

    @Test fun targetAlertsAgainWhenLowerThanLastAlerted() {
        assertEquals(Decision.TargetHit(750.0), decide(750.0, 800.0, 700.0, 800.0, 800.0))
    }

    @Test fun newLowTakesPrecedenceOverTargetHit() {
        assertEquals(Decision.NewLow(700.0), decide(700.0, 900.0, 900.0, 800.0, null))
    }

    @Test fun newLowNotRepeatedAtOrAboveLastAlerted() {
        assertEquals(Decision.None, decide(900.0, 950.0, 1000.0, null, 900.0))
    }

    @Test fun priceAboveTargetIsNone() {
        assertEquals(Decision.None, decide(900.0, 900.0, 800.0, 700.0, null))
    }

    @Test fun equalToLowWithNoPriorAlertIsNone() {
        assertEquals(Decision.None, decide(900.0, 900.0, 900.0, null, null))
    }

    @Test fun returningToPastLowWithNoPriorAlertIsNone() {
        assertEquals(Decision.None, decide(900.0, 1100.0, 900.0, null, null))
    }
}
