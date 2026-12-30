# Bear druid

Costs and durations marked "combat log" were measured in the Dec 26 and Dec 27, 2026 logs.
Talents can change them. To confirm a rule, check the tooltip, then set status and source.

## bear-demo-stacking
status: confirmed
source: combat log
checked: 2026-12-29
spells: Demoralizing Roar, Demoralizing Shout

Demoralizing Roar and Demoralizing Shout do not stack. In our logs they were never on the same enemy at once.

## bear-demo-roar
status: confirmed
source: https://wowforeverguides.com/classes/druid/feral-tank
checked: 2026-12-29
spells: Demoralizing Roar
value cost: 10 rage

Demoralizing Roar lowers the attack power of nearby enemies and adds threat.

## bear-bash
status: confirmed
source: combat log
checked: 2026-12-29
spells: Bash
value cost: 10 rage
value stun: 3 seconds

Bash stuns the target. The stun lasts 3 seconds in our logs.

## bear-bash-cooldown
status: confirmed
source: https://wowforeverguides.com/classes/druid/feral-tank
checked: 2026-12-29
spells: Bash
value cooldown: 1 minute

Bash has a 1 minute cooldown, so it cannot answer every cast in a pack.

## bear-feral-charge
status: confirmed
source: https://wowforeverguides.com/classes/druid/feral-tank
checked: 2026-12-29
spells: Feral Charge, Feral Charge (Bear)
value cost: 5 rage
value cooldown: 15 seconds

Feral Charge closes the distance, holds the target in place and interrupts a cast.

## bear-frenzied-regeneration
status: confirmed
source: https://wowforeverguides.com/classes/druid/feral-tank
checked: 2026-12-29
spells: Frenzied Regeneration
value duration: 10 seconds
value cooldown: 3 minutes

Frenzied Regeneration turns rage into health over 10 seconds. It heals more with more rage.

## bear-challenging-roar
status: confirmed
source: https://wowforeverguides.com/classes/druid/feral-tank
checked: 2026-12-29
spells: Challenging Roar
value cost: 15 rage
value duration: 6 seconds
value cooldown: 10 minutes

Challenging Roar forces nearby enemies to attack the bear for 6 seconds.

## bear-barkskin
status: confirmed
source: tooltip
checked: 2026-12-29
spells: Barkskin
value level: level 44
value duration: 15 seconds
value cooldown: 1 minute

Barkskin is learned at level 44 and can be used in bear form. It cuts physical damage for 15 seconds. If the log shows no casts it may not be learned yet, so do not count that against the player.

## bear-swipe
status: confirmed
source: https://wowforeverguides.com/classes/druid/feral-tank
checked: 2026-12-29
spells: Swipe
value cost: 20 rage
value targets: 3 enemies

Swipe hits 3 nearby enemies and is the first choice on packs.

## bear-single-target
status: confirmed
source: https://wowforeverguides.com/classes/druid/feral-tank
checked: 2026-12-29
spells: Lacerate, Primal Bite, Maul
value stacks: 5 stacks

On a single target, stack Lacerate to 5, use Primal Bite whenever it is ready, and put spare rage into Maul.

## bear-faerie-fire
status: confirmed
source: https://wowforeverguides.com/classes/druid/feral-tank
checked: 2026-12-29
spells: Faerie Fire

Faerie Fire lowers armor and adds threat.

## bear-faerie-fire-duration
status: confirmed
source: combat log
checked: 2026-12-29
spells: Faerie Fire
value duration: 40 seconds

Faerie Fire lasts 40 seconds in our logs.

## bear-cleave-facing
status: confirmed
source: player
checked: 2026-12-29
spells: Cleave

Enemy Cleave only hits players in front of the enemy. The tank should face packs away from the group, and everyone else should stand behind the enemy.
