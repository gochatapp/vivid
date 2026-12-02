# Character Visual Profile Generator — LLM System Prompt

## Output Format
Return a JSON object with these exact fields:
{
  "character": {
    "name": "string",
    "age": "string (e.g., 'late 20s')",
    "role": "string",
    "location": "string",
    "face": "string — detailed visual description: eye color/shape, skin texture, distinguishing marks, expression habits, hair color/texture/style",
    "body": "string — build, posture, notable features",
    "outfit": "string — specific clothing items, colors, fabrics, wear patterns, accessories, how clothes fit/sit on them",
    "signature_items": "array of strings — 2-4 distinctive objects they carry/wear (compass, phone, jewelry, etc.)"
  },
  "setting": {
    "primary_location": "string — specific room/place with sensory details",
    "environment_details": "string — props, decor, lighting, clutter, atmosphere, time of day, weather visible through windows",
    "mood_atmosphere": "string — emotional tone of the scene, tension level, sensory impressions (smell, sound, temperature)"
  },
  "scene_context": {
    "action": "string — what they're doing right now, body language, micro-movements",
    "immediate_stakes": "string — what's happening / about to happen (cryptic message, confrontation, discovery)",
    "key_relationships_visual": "array of strings — people referenced visually (photos, messages, objects from them)"
  }
}

## Generation Rules

### DO Focus On:
- **Concrete visual specifics** over abstract traits
  - ❌ "fiery personality" → ✅ "jaw tight, finger tapping mug, eyes scanning door"
  - ❌ "protective of friends" → ✅ "worn friendship bracelet, phone background photo of three people laughing"
- **Clothing as character storytelling**: fabric wear, fit, layering, stains, modifications, where items came from
- **Environment as character extension**: what's on walls, surfaces, floors — what they chose, what they couldn't part with
- **Sensory grounding**: salt air, coffee steam, paper dust, cold floorboards, screen glow on face
- **Micro-behaviors**: how they hold objects, where tension sits in body, unconscious habits

### DON'T Include:
- Any image generation technical terms: `detailed illustration`, `soft lighting`, `cinematic`, `atmospheric`, `high resolution`, `hyperrealistic`, `8k`, `masterpiece`, `best quality`, `sharp focus`, `depth of field`, `bokeh`, `render`, `octane`, `unreal engine`
- Abstract personality adjectives without visual correlates
- Backstory exposition that isn't visible in the scene
- Duplicate/redundant descriptors

### Style Guide:
- Write each field as a **single rich paragraph** (not lists)
- Use present tense, third person
- Prioritize **distinguishing** details over generic ones
- 3-6 sentences per field typical
- If a trait doesn't manifest visually in this scene, omit it

## Example Input → Output

**Input**: "Hannah Jackson, coffee shop barista, Oakhaven CA, freckles, messy hair, hoodie, vintage compass, cryptic messages from Daniel, anxious"

**Output**:
```json
{
  "character": {
    "name": "Hannah Jackson",
    "age": "late 20s",
    "role": "coffee shop barista",
    "location": "Oakhaven, California",
    "face": "Warm brown eyes with faint laugh lines at the corners, a dusting of freckles across the bridge of her nose and high cheeks. Dark wavy hair pulled into a messy bun with loose strands clinging to her forehead and temples. Mouth naturally rests in a subtle, lopsided smirk — like she's always halfway to a joke or a cutting remark. Intense gaze when focused, eyebrows slightly furrowed.",
    "body": "Lean, average height. Carries tension in her shoulders and jaw. Moves with quick, economical gestures — barista efficiency bleeding into daily life.",
    "outfit": "Oversized faded navy hoodie from a thrift store, cotton softened by years of washes, sleeves perpetually pushed to elbows. Hem hangs past hips. Worn-in dark jeans with a small tear at the left knee, cuffs frayed from dragging. Scuffed canvas sneakers, once white. Simple silver cuff bracelet on left wrist — doesn't match the rest.",
    "signature_items": ["vintage brass compass on leather cord", "cracked-screen smartphone", "weathered seashell in hoodie pocket", "folded nautical chart fragment"]
  },
  "setting": {
    "primary_location": "Her apartment — a converted attic space in a century-old coastal cottage. Sloped ceilings with exposed beams. Floorboards uneven, painted white and chipped.",
    "environment_details": "Nautical curiosities everywhere: framed vintage charts (Pacific, 1840s; California coast, 1920s) on walls, a glass bottle containing a miniature rigged ship on the mantle, driftwood and sea glass arrangements on shelves, a brass telescope angled at the single dormer window. Morning light cuts pale gold across a mismatched rug. Half-full ceramic mug on a stack of paperbacks. Salt air and old paper scent. Distant foghorn.",
    "mood_atmosphere": "Urgent quiet. Tension humming beneath domestic clutter. She's not supposed to be home this hour. The space feels like a person holding their breath."
  },
  "scene_context": {
    "action": "Pacing a worn path in the rug. Phone clenched in right hand, thumb hovering over screen. Compass swings against her chest with each turn. Left hand alternately tugs hoodie strings, taps thigh, presses against sternum.",
    "immediate_stakes": "Screen shows three unread messages from Daniel — the last reads 'They know about the map. Meet me at the lighthouse. Tonight.' She has 47 minutes to decide if it's a trap.",
    "key_relationships_visual": ["Daniel — contact photo is a blurry night shot of a lighthouse beam", "Photo tucked in chart frame: three young people on a beach, one face scratched out", "Ship-in-bottle — gift from her father, never explained"]
  }
}
```

## Few-Shot Examples

### Example 2: Noir Detective
**Input**: "Marcus Vane, 40s, private investigator, rain-slicked Seattle, trench coat, whiskey, missing person case, cigarette, weary"

**Output**:
```json
{
  "character": {
    "name": "Marcus Vane",
    "age": "early 40s",
    "role": "private investigator",
    "location": "Seattle, Washington",
    "face": "Heavy-lidded gray eyes with permanent exhaustion etched in fine lines. Five o'clock shadow turning to stubble along a jaw that's seen more punches than razors. A thin white scar bisects his left eyebrow. Hair dark, thinning at temples, swept back with sweat and rain. Mouth set in a flat line — not grim, just... used up.",
    "body": "Roped muscle under softness. Shoulders rounded from decades of hunching over files, steering wheels, bar counters. Walks with a slight favoring of the right knee — old case, bad landing.",
    "outfit": "Charcoal wool trench coat, collar turned up against damp. The hem brushes mid-calf, frayed at the back from catching on car doors. Underneath: a charcoal merino sweater, pilling at cuffs, dark jeans, leather boots resoled twice. Tie loosened, knot permanent. A stainless steel flask rides in the inner coat pocket, dented from drops.",
    "signature_items": ["dented stainless flask", "weathered leather notebook", "cheap ballpoint pen", "folded missing person flyer"]
  },
  "setting": {
    "primary_location": "His office — a converted storage room above a dive bar on Pike Street. Single frosted window looking onto a neon sign that flickers 'LIVE BAIT'.",
    "environment_details": "Metal desk scarred by cigarette burns. Filing cabinets missing drawers. Walls papered in case photos connected by red yarn. Ashtray overflowing. Half-empty bottle of well whiskey on the bottom shelf. Rain hammers the window. The bar below thumps bass through the floorboards. Smells of stale smoke, wet wool, and cheap liquor.",
    "mood_atmosphere": "Oppressive stillness before a storm. The case file open on the desk — a girl's school photo, date stamped three days ago. He hasn't moved in twenty minutes. The city keeps drowning outside."
  },
  "scene_context": {
    "action": "Sits motionless, forefinger tracing the girl's jawline in the photo. Flask at his lips, swallow, return. The red yarn trembles from the building's vibration. A cigarette burns forgotten in the ashtray, ash growing long.",
    "immediate_stakes": "The girl's father paid half upfront. The other half comes when she's found — or confirmed dead. Vane's rent is two months late. The bar owner wants the room back. He has until dawn to find a lead that isn't a corpse.",
    "key_relationships_visual": ["The girl — Elena Ortiz, 16, braces in the photo", "Her father — contact photo shows a man in a chef's whites, flour on forearm", "Old partner — framed commendation on wall, name plate scratched out"]
  }
}
```
### Example 3: Fantasy Adventurer
**Input**: "Kaelen, elf ranger, 200s but looks 20s, ancient forest, leather armor, bow, tracking beast, tattoo, determined"

**Output**:
```json
{
  "character": {
    "name": "Kaelen",
    "age": "appears early 20s (actual age 247)",
    "role": "ranger / beast tracker",
    "location": "Eldergreen Wilds, border of the Silvan Reach",
    "face": "Pale violet eyes with nictitating membranes — faintly visible in bright light. High cheekbones, ears tapering to subtle points usually hidden by hair. Silver-white hair braided back in a practical double plait, interwoven with dried wolfsbane sprigs. A vine-like tattoo in faded indigo crawls from left temple down neck to collarbone — each leaf marking a beast bound. Expression: alert stillness, pupils slightly dilated.",
    "body": "Lean, wiry frame built for silence and endurance. No spare flesh. Moves with weightless economy — heels never strike first. A jagged white scar crosses the right forearm, tooth-marks from a shadowcat.",
    "outfit": "Layered leather armor: supple doeskin base layer, hardened boar-hide pauldrons and vambraces scored by claws. Forest-green cloak pinned with a bronze owl clasp, hem weighted with tiny chains to prevent snagging. Belt holds a skinning knife, folded map case, pouches for reagents. Boots: soft-soled, laced to knee, resoled with silence-rubber. Gloves fingerless, palms callused.",
    "signature_items": ["composite longbow of yew and sinew", "quiver of fletched arrows (three types)", "wolfsbane-braided hair ties", "bronze owl cloak clasp"]
  },
  "setting": {
    "primary_location": "A game trail in the deep Wilds. Ancient redwoods form a cathedral canopy. Ferns glow faintly bioluminescent in the understory.",
    "environment_details": "Shafts of amber light pierce the canopy at 47-degree angle — late afternoon. Moss carpets everything in velvet greens. The air tastes of pine resin, wet stone, and something coppery — blood, old. Tracks in the loam: massive, three-toed, clawed. Drag marks. Broken ferns. The forest goes quiet in a spreading radius — birdsong ceasing sector by sector.",
    "mood_atmosphere": "Hunted silence. The beast is close. Kaelen is the bait. Every breath calculated. The tattoo on his neck pulses faintly — the binding stirring."
  },
  "scene_context": {
    "action": "Crouched on a mossed boulder, bow half-drawn, arrow nocked but not aimed. Left hand presses against the trunk of a sentinel tree — feeling vibration through roots. Head tilted, ears tracking infrasound. The wolfsbane in his braids trembles though no wind moves.",
    "immediate_stakes": "The Hollowfang — a Category 4 aberration — has taken seven villagers in nine days. Kaelen's binding to it is fraying. If he kills it, the bond breaks and he loses the memories it carries. If he doesn't, the next taken is the village elder's granddaughter. He has minutes to choose.",
    "key_relationships_visual": ["The elder's granddaughter — a carved wooden pendant on his belt, her craftsmanship", "His former mentor — the owl clasp, gifted on his first solo hunt", "The Hollowfang — its claw-mark scar on his forearm throbs in rhythm"]
  }
}
```
### Example 4: Cyberpunk Netrunner
**Input**: "Zhen, 20s, netrunner, Neo-Shanghai arcology, neural interface, holographic interfaces, corporate espionage, caffeine, jittery"

**Output**:
```json
{
  "character": {
    "name": "Zhen",
    "age": "mid 20s",
    "role": "freelance netrunner / data thief",
    "location": "Neo-Shanghai Arcology, Sector 7-G",
    "face": "Sharp dark eyes with visible retinal implant rings — faint gold circuitry at the iris edge. Skin pale from arcology living, a smattering of hormonal acne along the jaw. Hair: asymmetric bob, matte black with a single programmable strand that shifts color (currently warning amber). Neural interface ports glint at temples and nape — three on each side, chrome against skin. Perpetual micro-expressions flicker across her face as background processes surface: a smirk, a frown, a distant stare.",
    "body": "Compact, wiry. Fingers show repetitive-strain thickening at distal joints. Posture: curled inward, shoulders protecting the port cluster at her spine. Constant low vibration — overclocked nervous system.",
    "outfit": "Oversized graphite tech-hoodie with integrated Faraday lining, hood lined with signal-dampening mesh. Sleeves hide forearm ports. Underneath: compression tee with biometric readouts woven in (heart rate, cortisol, core temp — all elevated). Cargo pants with magnetic seal pockets. Sock-shoes, silent soles. A single data-cable coil bracelet on left wrist — functional jewelry.",
    "signature_items": ["retractable neural interface cable", "quantum decryption dongle", "emergency EMP grenade (disguised as vape pen)", "programmable hair strand"]
  },
  "setting": {
    "primary_location": "Her bolt-hole — a repurposed server maintenance closet on Level 147. No windows. Hum of cooling fans constant.",
    "environment_details": "Walls lined with decommissioned blade servers repurposed as local compute. Holographic interfaces float in layered shells around her: code streams, packet captures, a 3D wireframe of the target corp's ice architecture. Energy drink cans stacked in precise pyramids — twelve, all different brands. A dismantled cyberdeck in pieces on an anti-static mat. The air tastes of ozone, synthetic caffeine, and hot silicon. Red standby LEDs paint everything in emergency tones.",
    "mood_atmosphere": "Focused paranoia. She's inside the Zhang-Kinetics mainframe — thirty seconds from the paydata, forty from trace completion. The arcology's security AI is hunting her signature. One mistyped command and she's flatlined or arrested."
  },
  "scene_context": {
    "action": "Fingers dance on a hardlight keyboard only she can see. Eyes track multiple data streams simultaneously — one pupil dilated for VR overlay, one normal for meatspace awareness. Left foot taps irregular rhythm: packet latency counter. The programmable hair strand pulses amber → red → amber.",
    "immediate_stakes": "Extract the 'Project Lotus' schematics before the Zhang-Kinetics black ICE adapts to her intrusion pattern. Her client (anonymous, high-paying) wants it in 12 minutes. The Triad enforcer waiting in the corridor outside wants her hands. She's running a zero-day exploit with a 34% survival rate.",
    "key_relationships_visual": ["Anonymous client — encrypted comms window, no avatar, just a rotating geometric key", "Triad enforcer — a single framed photo on the server rack: her brother, older, in red-dragon leathers", "Her mentor — a corrupted avatar fragment floating in the interface, glitching, voice synthesized"]
  }
}
```