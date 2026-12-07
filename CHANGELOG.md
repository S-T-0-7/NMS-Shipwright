# Changelog

## 1.9.1

- **Fixed: the tool stopped working after a game update.** You'd get an error about the game
  code having changed, and nothing worked after that. Update if you saw it.
- **Your freighter's crew.** The Fleet page tells you which race your freighter's home system
  belongs to, and lets you move it to a Gek, Vy'keen or Korvax one. Your crew comes from there.
- **Build your own multi-tool.** Multi-tools get their own page. Pick the parts you want and it
  hunts for a seed that makes them, like the ship Designer does. Staffs too. Only real parts
  are on offer, so you can't end up with something the game wouldn't give you.
- **Fixed: multi-tools were all grey.** They're painted now, in the two colours the seed picks.
- **Every multi-tool the game has.** The page offered two. The game builds sixteen, and the
  rest were always within reach -- Sentinel, Atlantid, Exotic, the staffs the Autophage carry,
  the grub cannon, even the fishing rod. Pick one and put it on a tool of yours.
- **Parts have names.** The builder used to list them the way the game's files spell them:
  _LSIDEACC_, _TS5A_, _B33FACC_. Now it says left-side fitting, stock plate, barrel fin fitting.
- **Your tool says what it is.** The list calls each one by the game's own word for it --
  Experimental, Alien, Sentinel, Atlantid, Voltaic Staff -- instead of the name of a file.
- **Pistols and rifles.** An ordinary multi-tool is one or the other, and the game never writes
  down which, so the tool measures it: short ones are pistols, long ones rifles. The barrel is
  what decides, so the barrel list says which shape each one makes -- pick barrel 2 or 4 and you
  will get a rifle. Staffs are left out of this; a staff is a staff at any length.
- **See what a seed made.** Preview a seed and you get the list of parts it chose, in the same
  plain words, so you can tell what you are looking at.
- **Fixed: a staff with an empty slot came out covered in an orange ghost.** That ghost is the
  game's own builder showing you what could go there; it is not part of the staff. Nearly half
  of all staffs have an empty slot, and the one over the head was bigger than the staff.
- **Fixed: multi-tools lit both firing modes at once.** The little icons under your thumb come
  in two sets, laser and bolt, and the game shows one. Both were drawn, on top of each other.
- **Fixed: a ship could be given a multi-tool as its model.** The list of models to change a
  ship to had the multi-tool and the staff in it.
- **Build and find freighters.** On the Fleet page: look up a system to see the freighters that
  warp in with its fleet, or pick parts and search for a seed. Your base and cargo stay put.
- **Fixed: freighters in the lists were unrecognisable** -- drawn so close up you saw one hull
  panel.
- **Tidier menu.** Unlocks and Fleet are separate pages now, and so are Multi-tools and
  Companions.
- **Ships you have in storage show up**, under whatever name you stored them by.
- **Fly or land any ship that lands.** The toggle was interceptors-only. It works on fighters,
  explorers, shuttles, haulers, living ships and solar sails now. Freighters never land, so they
  don't get it.
- **Fixed: solar sails sat below the ground.** They sit on it, and the sails open when you
  switch to flying.
- **Fixed: a hauler's back legs went through the floor** when you switched it to flying.
- **Fixed: corvette modules.** A left or right part drew both halves at once, mirroring one
  could turn it inside out, and the gun's pieces didn't line up.
- **Better search odds.** How rare a design is now comes off a real sample, so the number is
  closer to the truth.
- **Backups tidy themselves up.** Still a backup before every change, but old ones go as new
  ones arrive. Save > Backups sets how many to keep -- 20 to start with, or 0 to keep the lot.
- **Faster.** Ship pictures load in about a second instead of ten, and the 3D views stop
  working when you're not looking at them.

## 1.9.0

- **Corvettes.** A new page shows the corvette in your save -- the whole ship drawn from the
  modules bolted to it, with every module listed by its in-game name and the position it stands
  at. Modules sitting at an angle the build menu has no rotation for are marked, since those are
  the ones you could not have placed from inside the game.
- **A builder, in a window of its own.** Pick parts from a palette of 172, drag them into place,
  and save the result back. Drag a module to slide it flat, hold Shift to raise and lower it, or
  take hold of the red, green and blue arrows to run along one axis at a time; the rings turn it
  about any axis, and three sliders do the same by the degree. Undo and redo go back eighty
  steps. Snap can be set to the build grid, to a finer step, or off altogether.
- **Parts snap together the way the game does.** Every module carries named sockets, and the game
  joins two modules by laying one part's socket exactly onto another's. The builder now reads
  those same sockets, so a part dropped near the ship seats itself and says which socket caught
  it. Measured against a ship built in game, fifteen of sixteen modules snap back to the exact
  position the game had them in; the sixteenth was placed through a glitch and has nothing to
  snap to.
- **Place anything anywhere.** The build menu's restrictions -- what may sit where, how many,
  which way round -- are checked while building and never re-checked when a save is loaded. A
  module written through the builder can therefore stand anywhere, at any angle, bolted to
  nothing, which is what people have been using clipping tricks to achieve. Confirmed in game: a
  turret rolled onto its side, a hab tumbled on all three axes and a thruster at 37 degrees all
  load and draw, and the game writes them back unchanged when it next saves.
- **The ship no longer has a ghost inside it.** The scene named after the corvette hull turned
  out to hold nothing but the build station's holographic preview, seventeen meshes of it, which
  was being drawn inside every corvette as a blue ship-shaped shell. The hull draws nothing now,
  because a corvette's body really is only the modules.
- **Every module in the build menu draws.** Module geometry comes from a second game table keyed
  by each module's style, rather than from guessing at names -- a thruster's model is called
  ZENGINEJ and a decoration's DECORATION_19, which no rule would have found. 171 of the 194
  modules in the build menu now draw, up from 128. The rest are interior walls, whose model
  depends on the room they sit in.
- **Shield generators are solid again.** The filter that drops a ship's shield bubble was matching
  on the word alone, so the corvette's five shield-generator parts -- thirty meshes each of real
  geometry -- were being thrown away with it.

## 1.8.7

- **Searches run about ten times faster.** Pinning a lot of parts puts a design at one seed in
  billions, and at ten million a second that was an afternoon's wait -- which is why designs got
  called impossible when the search had only given up. Part groups now use a lookup table rather
  than searching a list, the search draws RNG states directly instead of unpacking a seed per
  test, batches are small enough to stay in cache, and the work spreads over most of your cores.
  10.6 million seeds a second became 104 million: fourteen hours of searching is now seventy.
- **Honest estimates.** The wait is worked out from the speed your own machine managed last time
  rather than a fixed guess, so "Make it searchable" gives up far fewer parts. A search that finds
  nothing says which of three things happened -- too rare, stopped too early, or parts that all
  but rule out the colour -- instead of leaving all three looking the same.
- **The Iron Vulture's wings show up again.** A part whose pieces hang off a skeleton was taken
  for something the game animates and left out, so the Adrift hauler drew its centre section and
  nothing else. Only parts that actually carry a skin are skipped now.

- **Pick a colour, not a paint set.** Recolour asked which of three sets you wanted before it
  would show you any colours, which meant guessing where a colour lived: 16 of the 20 metallics
  are in no other set, true black is only in the freighter paints, and the rest mostly overlap.
  All 40 are on screen at once now, named, with the metallics kept in their own band because
  they look different. Whichever set can supply what you picked is worked out and stored for
  you. If one slot's colour is not in the same set as the others -- a save keeps one set per
  ship -- it is snapped to the nearest in that set and the message says so.
- **Emptying a ship slot works on a full save.** It needed a free slot to copy the shape of,
  so with all twelve full it refused -- which is exactly when you want it, and left having the
  game destroy a ship from your freighter as the only way out. It now builds the empty slot
  from the ship standing in it, which matches what the game writes field for field.
- The ship preview had an interceptor's body and trim colours the wrong way round, left over
  from the slot names being reversed. Fixed.

- **Landing gear and other jointed parts sit where they should.** Scene transforms are euler
  angles, and this read them in the wrong order -- Z then Y then X, where the game goes Y, X, Z.
  A joint turning about one axis comes out the same either way, which is why most of a ship
  looked right and only the rigs turning about two or three axes did not: an Explorer's gear
  broke into pieces hanging below the ship when flying. The order is read off the game's own
  data now, and a test holds it there.

- **Sentinel interceptors: the paint warning in 1.8.6 was wrong twice over, and both are fixed.**
  It named the two paint slots the wrong way round -- an interceptor's **body** is its Primary
  slot and its **trim** is the other, the same as every other ship, not reversed. And it warned
  about roughly half of all seeds when the real figure is a quarter: of the game's four overlay
  patterns only one is opaque enough to bury the paint, and the other three let it through.
  Checked in game on four ships given the same colour, one difference at a time. If you were
  told a seed could not be painted in 1.8.6, there is a fair chance it can. Recolour also puts
  the warning the useful way up: a seed like that keeps whatever colour it was born with, which
  is where pure-black interceptors come from. No paint will give you one -- the blackest paint
  the game has is matte, and matte black still catches the light.
- **Find a pure-black interceptor.** The black ones people hunt for are not painted, and paint
  cannot make one: the game's blackest paint is matte and still catches the light. They come
  from the pattern an interceptor's seed draws its body with. Of the four, two draw a colour of
  their own that no paint gets through -- one orange-brown, one near black -- and two let the
  paint in. That is half of all seeds with a body colour fixed at birth, and the black half is
  where every pure-black interceptor comes from. The Designer's new **Colour** choice searches
  for them, so "the shape I want, in black" is a search rather than luck, and Recolour now says
  which colour a fixed body will be rather than only that it is fixed.

- **The Designer can insist on a seed you can paint.** Which overlay an interceptor wears comes
  off a single draw from its seed, and so do its parts, so the two are tied together: a Stinger
  top flap paints on 58% of seeds against 92% with no top flap. Tick **Only seeds I can paint**
  and the search skips the rest -- it costs nothing, being four more numbers per seed.
- **Smaller download.** The build was shipping the static library and C headers from the
  emulator package -- 50 MB of what you would link a C program against, sitting next to the
  library the app actually loads and opened by nothing. The Windows installer drops from 27 MB
  to 23 MB and the install on disk from 118 MB to 70 MB, and the Linux AppImage sheds 33 MB of
  the same thing before it is even packed.
- Upgrading from an older build no longer leaves the files it dropped behind, so the saving
  reaches installs that are updated in place and not only fresh ones.

## 1.8.6

- **Fly button**: the ship viewer now shows a ship landed or flying -- landing legs tucking up
  into the hull, a Sentinel spreading its wings. It is under the My Ships viewer and the Designer
  preview. Works for Sentinel interceptors, Fighters, Explorers and Shuttles; ships it cannot do
  yet simply show no button.
- The movement is read out of the game's own takeoff animations, so the flying shape is the
  game's rather than a guess.
- **Ship guns are drawn now**, under the wing and pointing forward. They were missing before.
- A parked ship looks exactly as it did, so nothing changes until you press Fly.
- **Paint every part of a ship.** Recolour offered a body colour and a trim, and quietly wrote
  that trim into all four of the game's other paint slots -- so signage, small signs and the
  tertiary trim were forced to one colour. The game gives a ship **five** paint slots and draws a
  different handful of them per ship, so Recolour now asks which ones your ship actually draws
  and offers exactly those, each named for what it paints: body, markings, signage, small signs,
  trim. A Sentinel interceptor is built the other way round and gets **hull** and **pincers**
  instead, or just a body on the seeds that cannot take a second colour.
- **Recolour works on Sentinel interceptors, in any paint set.** 1.8.5 forced them to the
  metallic set, believing the game drew nothing else on an interceptor. It does: an interceptor
  painted from the Freighter set comes out that colour, **including true black**, which the
  metallic set has not got. Every set is offered again for every ship. An unpainted interceptor
  is also not "default red" as the old note claimed -- it wears the colour its seed gives it,
  which runs from black through orange to near-white.

- **"Where to find it in the game" no longer invents a star system.** A seed can be run back
  through the generator to the system that made it, but nothing in a seed says how far back that
  system is, so the search tries thousands of distances and any one of them can land on an address
  that merely looks real. Better than one seed in ten was given a home it never had -- fly there
  and a different ship is parked at it. Every candidate is now generated and checked before you
  are shown it, and the app says what is actually waiting: "Waiting at the space station as a
  hauler", "Waiting at the crash site as a sentinel interceptor". 45 of 400 random seeds used to
  be handed a system; of 3,000 put through the new check, none were.
- **Says when a Sentinel's hull cannot be painted.** Roughly half of all interceptor seeds colour
  their hull from the seed itself rather than from paint -- the game draws that part from its rock
  palette -- so painting one of those changes its pincers and leaves the hull as it was. That is
  why an interceptor sent to black comes back grey. Recolour now says so above the colours, and
  the Designer marks those seeds **SEED COLOUR ONLY** in its results, so you can take one of the
  other seeds that builds the same ship and paint the whole thing.

- **Quests read as quests now**, not as mission ids. The game names a storyline rather than its
  steps -- all six steps of "Alone Amidst the Stars" share that one title -- so every row used to
  say `ACT1_STEP3`. Each step is now labelled with the line the game writes into your log when you
  reach it, with the id kept as a tag underneath, and a storyline's heading carries its subtitle.
  Names the game fills in as you play ("Trade Surge: %SYSTEM% System") were being thrown away
  whole for having a blank in them, which cost 46 quests their name; they are back. The internal
  helper quests the game never names keep their id as written rather than being dressed up.
- **The 3D viewer's buttons moved onto the model.** The angles are one control in the bottom
  corner, and spin and landed/flying are icons in the top corner that light up when they are on,
  so the ship gets the whole box. The New ship preview has them too, which it never did.
- **One set of buttons across the app**: icons on the ones worth an icon, a single highlighted
  button for whatever a panel is really for, and red for anything that throws work away (Remove
  this ship, Remove my paint, Empty slot), so they stop all looking equally safe.
- The Designer's three rows of buttons are grouped and labelled, with installing a design into
  your save set apart as its own step, and the seed search says which of its two searches is
  which. Inventory separates the bulk fixes from the slot count. The menu carries page icons.

## 1.8.5

- The Designer preview no longer **jumps back to the default angle** every time you pick a part --
  it keeps the angle and zoom you set, so you can line up a front-only part and add pieces without
  the view snapping around. Double-click resets it, and there are now **angle buttons** (Front,
  Side, Top, Back, 3/4, Spin) under the preview, the same as the My Ships viewer.
- The **version number** now shows at the bottom of the left-hand menu, so after an update you can
  tell at a glance which build you have installed.
- **Find a ship by colour**: Design & Find now takes a colour as well as parts, for Sentinel
  interceptors too, and "Find in game" returns the real systems whose ship is that colour, with the
  portal glyphs to fly there and claim it. A Sentinel's colour comes from its seed, so this is how
  you get, say, a white interceptor -- search for one and go find it. The system scan also reaches a
  bit further out.
- **Sentinel recolour** actually shows up now. The game only draws the metallic palette on an
  interceptor -- colours from any other paint set are saved but never rendered, so the ship kept
  its default red/orange. Recolour now uses metallic paints for Sentinels, and says so.
- **Linux support**: there is now a Linux build (an AppImage) alongside the Windows installer, both
  attached to each release. It finds No Man's Sky through Steam/Proton -- including the save inside
  the game's Proton prefix -- and opens in your browser instead of a native window.
- Notifications float on their own layer now, so a pop-up no longer pushes the page around, and the
  app has had a visual tidy-up (cleaner cards, buttons and spacing).

## 1.8.4

- Fixed **seed search**: it was crashing with an internal error for every ship that has a colour
  seed (fighter, hauler, explorer, shuttle, exotic, solar), so no design search could run. It works
  again.
- Tech the tool fits to a ship (making or converting one -- especially to a Sentinel interceptor)
  is now marked as known in your save, so the game keeps it instead of stripping it the next time
  the save loads.
- New installer: smaller download (about 25 MB instead of 60) and a standard Windows setup, with a
  proper entry in Settings > Apps and a clean uninstaller. The app itself is unchanged.

## 1.8.3

- **Starborn Phoenix**: the special ship now appears in the New ship type list (My Ships -> New
  ship) marked with a ★, and spawns exactly as it is -- its own model, S-class stats and tech.
- Exotic ships now build correctly: the **Royal** and **Squid** families render as separate ships
  instead of the squid showing on top of everything, so exotics can be designed part by part like
  any other type. (The game truncates part names, which the 3D view was not accounting for.)
- **Remove ship**: a ship page now has a Remove button (under More) to empty its slot. A backup is
  made first; undo it from Save > Backups.
- Fixed an error when choosing the game-data folder (an internal name was not in scope). The folder
  was still set, but it popped an error.

## 1.8.2

- Fixed a crash on opening some saves -- a save carrying a byte that is not valid UTF-8 would fail
  with "'utf-8' codec can't decode byte 0x80". Such saves now load and edit normally.
- The New ship panel has a **Cancel** button (and an ✕) to close it without making any changes.

## 1.8.1

- New ship (My Ships → New ship): you can now pick **any** slot, not just empty ones -- choosing a
  slot that already holds a ship replaces it and keeps its inventory & tech. "Copy inventory & tech
  from" is optional now: leave it on **Standard** for a fresh, empty ship instead of a copy.
- Fixed the **Game data → Choose...** button, which did nothing when clicked. It now opens the
  folder picker.
- Ship parts read clearly everywhere: tidy labels for every ship type (no more raw ids), and named
  shapes for the distinct parts (solar sails, hauler cockpits and wings, and more).
- Picking a part in the Designer now fills the preview instead of showing it tiny inside the whole
  ship.

## 1.8.0 — first public release

Renamed to **NMS Shipwright**. Design, find and edit No Man's Sky ships, recolour them, and edit
your save -- everything read from your own copy of the game, nothing bundled. Works with the game
update of 1 October 2026.

## 1.7.7

- Works with the No Man's Sky update of 1 October 2026 (game build 88,545,352). The tool noticed
  the new build, re-read the game's files and re-found the generator addresses by itself; nothing
  in it needed changing for the new version.
- Fixed the deep health check, which could not reach the system generator after the code was
  split into modules.
- The nine known ships the generator is checked against are now part of the test suite, so a
  future update that changes how ships are built will be caught straight away.

## 1.7.6

- Changing a ship you already own is no longer hidden: "Change its parts" sits next to the seed on
  the ship's page, instead of inside the "More" section.
- Editing a ship now points "Into your save" at that same ship, so a seed you find replaces it
  rather than adding another one.
- Pinning all of a ship's parts makes the search hopeless (one ship in billions), so editing offers
  **Make it searchable**: it sets the fiddliest details back to "Any", cheapest first, until a
  result should take about two minutes. Those parts may come out different.

## 1.7.4

- Paint is now stored the way the game stores it: a palette and the index of the colour inside it.
  It used to store index -1 with a loose RGB value, which left the game to repaint the ship after
  building it -- visible in game as a flash of the ship's own colours before the paint appears.

## 1.7.3

- Ship stats (damage, shield, hyperdrive, manoeuvrability) can be read and edited on the ship page,
  along with the ship's class.
- The ranges come from the game's own table, per ship type and class, and edits outside them are
  refused: a class C fighter's damage bonus is 8 to 15, an S-class one's 70 to 90.
- "Best possible" sets every stat to the highest the game would ever roll for that ship and class.

## 1.7.2

- Inventories can gain and lose slots, not just "unlock everything": type a number and press Set,
  or click a cell to add or remove that one slot.
- The limits come from the game's own inventory table, per ship type and class: a C-class fighter
  tops out at 50 general slots, an S-class hauler at 120, multi-tools at 21 to 60, and so on.
- "Max" now fills to the game's real maximum instead of the visible grid.
- A slot holding something cannot be removed by accident: empty it first.

## 1.7.1

- Sentinel ships made by the tool now get the **Pilot Interface** (interceptors have one and no
  other ship does) and the game's own **interceptor mark**, the ROBOT_SHIP ship stat. Without that
  mark the game treats a ship with sentinel parts as an ordinary starship.
- Turning an interceptor back into a normal ship removes both again.
- The "wrong parts" warning on a ship page now only fires for parts belonging to the other kind of
  ship. A ship simply missing a part (a starter ship with no hyperdrive) is not a fault.

## 1.7.0 — first public release

The app now works on anyone's PC, and ships nothing that belongs to Hello Games or to anyone else.

- **Finds No Man's Sky by itself**: Steam (including games installed on other drives), GOG and the
  Microsoft Store. If your copy is somewhere unusual, Save → Game data has a folder picker.
- **No game data is included in the download.** Ship parts, item tables, models and text are read
  out of your own install the first time they are needed, and again after a game update.
- Ship pictures come from the built-in 3D viewer, so no part images are bundled either.
- The download is smaller: 66 MB instead of 90 MB.

### Ships
- The Designer preview now starts empty and adds each part as you pick it, instead of showing a
  complete ship from the start.
- Sentinel chin parts use the community chart names: Jowls, Block, Grill, Winch, Riot, and the
  Stolas, Clipper, Fang and Venom teeth. The chin lives under the "Wings" mid-section, which is now
  labelled so it is findable.
- New sentinel ships get interceptor equipment (Anti-Gravity Well, Luminance Engine, Crimson Core,
  Aeron Shield, Sentinel Cannon) and S class, instead of a copy of the donor ship's parts. Ships
  made before this can be fixed with "Fit its own parts" on the ship page.
- "Put in my save" works from every seed result: a new ship slot, or replacing one you own,
  changing the ship type when needed. The save is read back afterwards to prove the ship is there.
- Designs can be saved to files and opened again, and installed straight into a save.

### Searching
- The time limit is optional; searches run until you stop them.
- A live estimate shows the real speed and how long a result should take, from the odds of the
  design, weighted the way the game weights rare parts.

### Colours
- Recolour rebuilt: Body and Trim, every colour named, only the paint sets that apply to ships,
  and the 3D preview updates as you click.

### Robustness
- Copies of game files read while the game is updating are no longer treated as complete.
- Sharper shading, so flat panels no longer come out smeared.
- 18 automated tests, including a check that the app works with nothing bundled.
