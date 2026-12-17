BEELINE - Bee Swarm Simulator helper with token detection
=========================================================

WHAT IT DOES
  Over and over: resets you to your hive -> makes honey -> walks your
  recorded route to your field -> gathers in a pattern. While gathering,
  it watches the screen for tokens, walks over them, and walks back to
  where it was so you stay in the field.

------------------------------------------------------------
SETUP (one time)
------------------------------------------------------------
  1. Right-click "BeeLine.zip" > Extract All > pick your Desktop.
  2. Open the new BeeLine folder and double-click "Install BeeLine.bat".
     - If it installs Python, it asks you to close the window and
       double-click it again. Do that.
     - If Windows shows a blue "Windows protected your PC" box, click
       "More info" then "Run anyway".
  3. When it says "All done", BeeLine opens and a BeeLine shortcut is
     on your desktop. Use that shortcut from now on.

  If you used the old BSS Macro, BeeLine offers to bring in your
  recorded routes the first time it opens. Click Yes.

------------------------------------------------------------
KEYS (work while you're in Roblox)
------------------------------------------------------------
  F1 = Start      F2 = Pause / Resume      F3 = Stop
  F5 = Finish recording a route
  F6 = Bag full setup (two presses)
  F7 = Take a picture of the game to teach tokens

------------------------------------------------------------
1. ROUTES (Fields tab)
------------------------------------------------------------
  Click "Record new route", type the field name, click OK. BeeLine
  resets you and waits until the game is still. Walk from your hive to
  the MIDDLE of the field (W A S D, Space, E for the cannon). Press F5
  when you get there.

  BeeLine remembers how the view looks at the start and at the field.
  Every round it turns the camera to match the start before walking,
  then checks the view at the end. If it didn't reach the field, it
  resets and tries again (up to 2 times) and tells you on Discord.
  Routes recorded before version 1.6 don't have these pictures: record
  them again to get the checks.

  Turning the camera: use , and . (most exact), or drag with the RIGHT
  mouse button - BeeLine records and replays mouse turns too, and turns
  the camera back before the next round. Mouse turns replay a little
  less exactly, so for best results:
  - turn Windows "Enhance pointer precision" OFF (Settings > Mouse >
    Additional mouse settings > Pointer Options)
  - don't change your Roblox camera sensitivity after recording
  - avoid the arrow keys for turning

  HIVE SLOTS: pick your hive slot (1 to 6) on the Home tab. Each slot
  has its own routes, so record your routes once per slot you use.
  When you change the slot, BeeLine switches to that slot's routes.
  Routes recorded before version 2.8 are used for every slot until
  you record one for that slot.

  WAY BACK (keeps your pollen): resetting empties nothing, but it
  can lose the pollen you are carrying. So record a way back too:
  pick the route in the list and click "Record way back". BeeLine
  walks you to the field with your route, then you walk back to your
  hive and stand on the hive pad (where "Make Honey" shows) and press
  F5. From then on BeeLine walks home instead of resetting. If the
  way back misses the hive, it resets for that round and tells you on
  Discord. Routes with no way back say "- no way back yet".

  Tips for routes that work every time:
  - keep the same camera zoom
  - record without haste or speed boosts active

------------------------------------------------------------
2. TEACH TOKENS (Tokens tab)
------------------------------------------------------------
  While gathering, BeeLine looks for tokens about every 0.6 seconds,
  even in the middle of a pattern step. When it sees some, it grabs
  them one after another (nearest first), walks back once, then looks
  again for any it couldn't see while it was away.

  1. Stand in your field while there are tokens on the ground.
  2. Press F7. A picture of your game opens.
  3. Use the mouse wheel to make the red circle about as big as a token.
  4. LEFT-click the middle of each token. Teach a few different kinds
     (haste, boost, etc), and the same kind at different distances.
  5. Green boxes = tokens BeeLine is sure about. Yellow boxes = guesses:
     LEFT-click a yellow box if it's a token, RIGHT-click if it isn't,
     or press "All yellow ones are tokens".
  Also useful in that window:
  - RIGHT-click anything with a green box that isn't a token (for
    example a blue flower). BeeLine then ignores things like that.
  - "Click my character": pick it, then click yourself once so it knows where you
    stand on screen.

  AI CHECKER: each time you close the teach window, BeeLine trains a
  small AI on your answers (tokens you clicked, things you right-clicked,
  and bits of your field). After that, every spot it finds has to pass
  the AI check too, so flowers get filtered out. The Tokens tab shows
  how much it has learned. The more you teach, the better it gets.

  QUICK WAY TO TEACH LOTS AT ONCE: teach 2-3 tokens with F7, then just
  let BeeLine farm. It keeps pictures of anything that might be a token.
  Later click "Sort guesses" on the Tokens tab: you see 50 at a time.
  Click the wrong ones (once = not a token, twice = token), then press
  "The rest ARE tokens" or "The rest are NOT tokens". Close the window
  and the AI checker learns from all of them.

  "Test detection" opens the same window for what's on screen right now,
  so you can right-click any mistakes there too.
  Sensitivity slider: lower it if it chases things that aren't tokens,
  raise it if it misses tokens.

------------------------------------------------------------
GATHER PATTERNS (Settings tab)
------------------------------------------------------------
  Besides the built-in shapes, BeeLine can use community pattern files
  (.lua files with Walk / WalkAsync / Sleep / KeyPress lines).
  - Kettle (by Dully176, modified by sev3482) comes included and is
    picked for Pine Tree automatically.
  - "Import pattern file..." adds another one.
  - Set "Your Movement Speed" to the Movement Speed shown in your
    in-game Stats. Patterns use it to work out how long to walk. If a
    pattern walks out of the field, raise the number;
    if it stays too small, lower it.

------------------------------------------------------------
3. BAG FULL DETECTION (Settings tab, recommended)
------------------------------------------------------------
  Make honey so your bag is EMPTY. In Roblox, put the mouse just inside
  the RIGHT end of the pollen bar and press F6, then just inside the
  LEFT end and press F6 again.
  BeeLine then reads the bar as a percentage while it runs:
  - it goes home when the bag reaches the % you set in Settings
    (95% to start with), and
  - while making honey it keeps watching the bar and only heads back
    out once it is really empty.
  The Home tab shows the bag % while gathering. If you set this up
  before version 1.5, press F6 twice again (bag empty) to get the %.

  POLLEN CHECK: while gathering, BeeLine watches the Pollen number at
  the top of the screen. If it doesn't go up at all in the first 25
  seconds, you're not in the field: BeeLine resets and tries again
  (and stops after 4 misses in a row, telling you on Discord). If it
  went up and then stops for 25 seconds, your bag is full, so it goes
  home even without bag detection set up.

  MAKING HONEY: BeeLine presses E at the hive and then watches the
  blue balloon above your hive. It keeps making honey until the
  balloon is gone (and the bag is empty, if bag detection is set up),
  and presses E again if converting stops early. If it can't see the
  hive's buttons at all, it waits the "convert seconds" from Settings.

------------------------------------------------------------
4. GO
------------------------------------------------------------
  Pick your field on the Home tab, click Start (or press F1 in Roblox).
  Don't touch the mouse or keyboard while it runs. The Home tab shows a
  live view of what BeeLine sees.

------------------------------------------------------------
DISCORD UPDATES (Discord tab)
------------------------------------------------------------
  In Discord: Server Settings > Integrations > Webhooks > New Webhook,
  pick a channel, Copy Webhook URL. Paste it in the Discord tab and
  press "Send a test message". BeeLine then posts when it starts and
  stops, each round's result with a screenshot, missed fields and
  errors. Every hour it also sends a report: rounds, bag-fulls, tokens,
  time spent gathering / making honey / travelling, and a chart of
  your bag % and activity ("Send a report now" shows one straight away).

------------------------------------------------------------
UPDATING BEELINE (from version 1.8 on)
------------------------------------------------------------
  1. Download the new BeeLine.zip into your Downloads folder. Don't
     unzip it (a name like "BeeLine (2).zip" is fine too).
  2. Open BeeLine. It notices the new version and asks "Update now?".
     Click Yes. (Or click "Update BeeLine" on the Home tab.)
  BeeLine swaps in the new program files, keeps your routes, settings,
  token pictures and AI checker, and restarts itself.
  From 1.9 it also checks BeeLine's GitHub page when it opens, so new
  versions can be installed without downloading anything yourself.

------------------------------------------------------------
TROUBLESHOOTING
------------------------------------------------------------
  - Keys don't do anything in Roblox: make sure BeeLine is open.
  - It walks to the wrong place: record the route again; keep the same
    camera zoom as when you recorded.
  - It wanders out of the field chasing tokens: lower "How far tokens
    may pull you" in Settings.
  - Something went wrong: send the file beeline_log.txt from the
    BeeLine\data folder.

  Pictures the detector saw while running are kept in data\seen. They
  can be used later to train a stronger AI model for your screen.
