"""Reference corpus for R6 (copied work): 50 synthetic work artifacts.

R6 compares every artifact in the consented sessions against this fixed corpus
of common, generic work notes [ASSUMPTION: the spec asks for a 50-item reference
corpus without providing one]. All entries are invented for this prototype;
none is copied from a real template or from the generator's sentence pools.
The corpus is deliberately varied across trades and office tasks so that
genuine artifacts do not share long word sequences with it.
"""

from __future__ import annotations

REFERENCE_ARTIFACTS: tuple[str, ...] = (
    "Weekly stock count for the north depot: counted pallet racks A through D, recorded "
    "forty-two missing cartons, flagged two damaged crates for the supervisor and updated "
    "the reorder sheet.",
    "Lesson plan for Tuesday: introduced fractions with paper strips, worked six examples on "
    "the board, gave a ten-question worksheet and collected exit slips from every desk.",
    "Customer reply draft: thanked the buyer for the order, explained the two-day dispatch "
    "delay, offered a replacement courier at no charge and confirmed the new tracking link.",
    "Monthly rent ledger: listed every flat, marked payments received before the fifth, "
    "circled three late cheques, totalled arrears and sent reminders to the tenants concerned.",
    "Travel itinerary: booked the morning train to Pune, reserved a hotel near the station, "
    "scheduled two client visits and kept Wednesday afternoon free for the return journey.",
    "Garden log: watered the tomato beds on alternate mornings, staked the climbing beans, "
    "pulled weeds along the east wall and noted the first flowers on the chilli plants.",
    "Interview panel notes: scored four candidates on communication, problem framing and "
    "teamwork, agreed the second candidate stood out and listed two follow-up questions.",
    "Event checklist: confirmed the hall booking, arranged forty chairs, tested the projector "
    "cable, printed name badges and asked the canteen to deliver tea at four.",
    "Repair estimate: replaced the worn brake pads, resurfaced both front discs, quoted "
    "labour for ninety minutes and warned that one wheel bearing may need attention soon.",
    "Recipe card: soaked the chickpeas overnight, browned onions with ginger and garlic, "
    "simmered with tomatoes and spices for thirty minutes and finished with lemon juice.",
    "Safety briefing: covered fire exits, assembly points, the location of the first-aid box "
    "and the rule that forklifts must always sound the horn at blind corners.",
    "Budget draft for the school fair: listed stall fees, banner printing, prize ribbons and "
    "refreshments, added a contingency and proposed ticket prices for adults and children.",
    "Site inspection report: checked scaffolding ties, guard rails and harness records, "
    "photographed one loose plank and requested repair before the next shift begins.",
    "Volunteer roster: assigned two people to registration, three to the water station, one "
    "to first aid and kept two floaters free for the afternoon rush.",
    "Book club notes: compared how each member read the final chapter, disagreed gently "
    "about the ending, chose a shorter novel for next month and agreed to meet at the cafe.",
    "Computer setup checklist: installed the browser, updated the operating system, joined "
    "the office network, mapped the shared drive and tested printing on both floors.",
    "Housing society minutes: confirmed lift maintenance on Friday, approved new parking "
    "stickers, noted complaints about late garbage collection and asked for a letter to the "
    "contractor.",
    "Product photo list: shot front, back, label and in-use angles for fourteen items, kept "
    "the same white background and renamed every file with the stock code.",
    "Field survey sheet: recorded household size, cooking fuel, water source and distance to "
    "the nearest health centre for sixty homes along the canal road.",
    "Training agenda: morning session on spreadsheet formulas, lunch break, afternoon "
    "practice on sorting and filters, closing quiz and a short feedback form.",
    "Courier manifest: sealed eleven parcels, printed address labels, logged weights against "
    "the dispatch register and handed the batch to the driver at half past five.",
    "Kitchen prep list: chopped onions and tomatoes, soaked rice, marinated the paneer, "
    "mixed the dough and labelled every container with the date and shift.",
    "Playground duty note: watched the slide and swing area during lunch, stopped one child "
    "from climbing the fence and walked the injured knee to the school nurse.",
    "Local history summary: described the old market street, listed three buildings that "
    "remain, mentioned the tram line that closed in the sixties and pointed to two photos.",
    "Client onboarding form: collected the company name, billing address, contact numbers, "
    "preferred delivery window and the name of the person authorised to approve invoices.",
    "Machine log: started the press at seven, recorded two stoppages for paper jams, "
    "completed the knife change at noon and signed the shift handover sheet.",
    "Music rehearsal plan: warmed up with scales, rehearsed the opening hymn twice, slowed "
    "the bridge section, marked breathing points and ended five minutes early to move chairs.",
    "Compensation spreadsheet: recorded the affected crop area, entered the support amount "
    "per hectare, subtracted earlier advances and prepared the bank transfer list.",
    "Cleaning schedule: mopped the lobby before opening, wiped the glass doors, emptied bins "
    "on every floor, refilled soap dispensers and logged the time each area was finished.",
    "Packing slip: included the return form, checked off the charger and manual, added the "
    "warranty card and sealed the outer carton with the company tape.",
    "Community meeting flyer: announced the date, listed the three topics, added the venue "
    "sketch, printed the contact number and noted that tea would be served.",
    "Thermal comfort note: compared room temperature in the morning and afternoon, checked "
    "the fan speed, noted that the west windows heat up after lunch and suggested lighter "
    "curtains.",
    "Blood donation camp schedule: arranged registration desks, refreshment table and "
    "recovery cots. Briefed four volunteers on the consent form, kept a wheelchair near the "
    "entrance and confirmed the ambulance on call.",
    "Website content review: fixed two broken links, shortened the welcome paragraph, "
    "replaced an outdated photo, added the new phone number and checked the page on a small "
    "screen.",
    "Warehouse safety audit: inspected extinguishers, checked aisle widths, confirmed that "
    "all boxes are stacked below the marked line and photographed one blocked exit.",
    "Science fair judging guide: explained the score sheet, reminded judges to interview "
    "each team for five minutes, asked for short written comments and set the tie-break rule.",
    "Expense claim: attached taxi receipts, listed the client meeting purpose, deducted the "
    "advance paid in cash and asked for reimbursement to the same bank account.",
    "Seed bank index: numbered forty packets of okra, spinach and millet, recorded the "
    "collection village and month, sealed the lids and placed the tray in the cool cupboard.",
    "Library shelf check: scanned the first three bays, set aside nine misplaced books, "
    "noted two torn covers for repair and updated the missing-title list.",
    "Orientation welcome note: introduced the team leads, explained the lunch rota, showed "
    "where stationery is kept and reminded new joiners to bring their identity card.",
    "Rainwater pit work: dug the soak pit, lined the sides with brick, filled the base with "
    "gravel and sand, covered the top with a lid and marked the inlet pipe.",
    "Short play script: opens with two neighbours arguing over a broken pot, a child notices "
    "the real culprit, the pot maker settles the dispute and everyone shares tea at the end.",
    "Fuel log for the van: filled the tank on Monday, recorded the distance counter, entered "
    "the litres and cost, and noted the next service date on the dashboard sticker.",
    "Job posting draft: described the role as a records assistant, listed typing and filing "
    "duties, asked for a short test at interview and gave the office address and joining date.",
    "Collage materials list: old newspapers, cotton wool, coloured paper, two glue sticks, "
    "safety scissors and a large chart paper for the class display board.",
    "Sewing pattern note: measured the shoulder, cut two sleeve panels, notched the curves, "
    "pinned the hem and reminded the tailor to leave an extra inch for children.",
    "Electricity outage register: logged the feeder trip at nine, noted the fuse replacement, "
    "recorded restoration at ten past ten and informed the ward office by phone.",
    "Museum guide script: welcomes visitors, points out the stone pillar near the gate, "
    "explains the trade route map in the first hall and ends at the coin cabinet.",
    "Cricket practice plan: fielding drills first, then batting in the nets, a short bowling "
    "spell for the under-sixteen group, and a team talk about running between the wickets.",
    "Village census reminder: visit each household after dinner, confirm the family member "
    "list, update the school status column, take a signature and return the forms by Friday.",
)
