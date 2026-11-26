"""
Curated Catalog & Database Ledger for Historic 'First-Time in GTA 6' Moments.
Tracks first breakthroughs (first alligator encounter, first jet stolen, first 5-star chase,
first supercar top-speed test, first strip club visit, etc.) to ensure high-interest
historic moments are prioritized, published once, and never duplicated.
"""
import logging
from typing import List, Dict, Any, Optional, Set
from datetime import datetime, timezone, timedelta
from src.db.database import get_db_session, init_db
from src.db.models import FirstTimeEvent

logger = logging.getLogger("first_time_ledger")

# Curated catalog of historic First-Time GTA 6 Launch Breakthroughs across all streams
SEEDED_FIRST_TIME_EVENTS = [
    {
        "creator": "IShowSpeed",
        "event_category": "SPEED_COP_CHASE",
        "headline": "IShowSpeed Gets 5 Stars In 30 Seconds In Vice City & Barks At SWAT",
        "stream_url": "https://www.youtube.com/watch?v=qSyo5d-dVzA",
        "stream_timestamp_offset": "01:15:30",
        "section_range": "*01:15:30-01:16:40",
        "viral_hook": "SPEED GETS 5-STAR SWAT WANTED LEVEL IN GTA 6 💀🚨",
        "priority": 100,
        "metadata_json": {
            "tags": ["IShowSpeed", "Speed", "GTA6", "ViceCity", "SWATChase", "GamingReels"],
            "caption": "IShowSpeed triggered an instant 5-star police response in Vice City and started barking at SWAT armored trucks! Speed's reaction is unmatched energy! 💀🚨\n\nIs Speed the funniest streamer in GTA 6? Drop a comment! 👇\n\n#GTA6 #IShowSpeed #Speed #ViceCity #GTA6Moments #GamingReels #ReelsViral",
            "has_facecam": True,
            "cam_position": "mid_left",
        },
    },
    {
        "creator": "IShowSpeed",
        "event_category": "SPEED_KAI_LIVE_MILLION",
        "headline": "IShowSpeed & Kai Cenat Race To $1 Million Live In GTA 6",
        "stream_url": "https://www.youtube.com/watch?v=91c96JtcIFg",
        "stream_timestamp_offset": "LIVE",
        "section_range": "LIVE:65",
        "viral_hook": "SPEED x KAI CENAT LIVE $1M GTA 6 RACE 🔴🔥",
        "priority": 99,
        "metadata_json": {
            "tags": ["IShowSpeed", "KaiCenat", "GTA6Live", "ViceCity", "GamingReels"],
            "caption": "IShowSpeed and Kai Cenat went LIVE racing to $1,000,000 in GTA 6! Pure chaos on highway chases right now! 🔴💸\n\nWho wins this race — Speed or Kai? 👇\n\n#GTA6 #IShowSpeed #KaiCenat #ViceCity #GTA6Live #GamingReels",
            "has_facecam": True,
            "cam_position": "bottom_left",
            "is_live": True,
        },
    },
    {
        "creator": "IShowSpeed",
        "event_category": "SPEED_38M_FIRST_DRIVE",
        "headline": "IShowSpeed Wrecks Supercars Across Vice City Bridge In 38M View Stream",
        "stream_url": "https://www.youtube.com/watch?v=hwSg39yIBGU",
        "stream_timestamp_offset": "00:45:10",
        "section_range": "*00:45:10-00:46:20",
        "viral_hook": "SPEED LOST CONTROL IN VICE CITY (38M VIEWS) 🤯🚨",
        "priority": 98,
        "metadata_json": {
            "tags": ["IShowSpeed", "GTA6", "ViceCity", "SupercarCrash", "GamingReels"],
            "caption": "From IShowSpeed's 38M-view mega stream — Speed tried maxing out a supercar over Vice City bridge and chaos unfolded in seconds! 🤯🚗\n\n#GTA6 #IShowSpeed #ViceCity #GTA6Gameplay #GamingReels",
            "has_facecam": True,
            "cam_position": "mid_left",
        },
    },
    {
        "creator": "IShowSpeed",
        "event_category": "SPEED_FIRST_MEETING_LUCIA",
        "headline": "IShowSpeed First Reaction To Seeing Lucia In GTA 6 Story",
        "stream_url": "https://www.youtube.com/watch?v=qSyo5d-dVzA",
        "stream_timestamp_offset": "00:22:15",
        "section_range": "*00:22:15-00:23:25",
        "viral_hook": "SPEED FIRST REACTION TO LUCIA IN GTA 6 🤯🔥",
        "priority": 97,
        "metadata_json": {
            "tags": ["IShowSpeed", "Lucia", "GTA6Story", "SpeedReaction", "Gaming"],
            "caption": "Speed couldn't believe his eyes when Lucia appeared on screen in the opening chapter! His live reaction broke the internet! 🤯💥\n\nWhat was your reaction when you first saw GTA 6 graphics? Tell us below! 👇\n\n#GTA6 #IShowSpeed #Speed #Lucia #ViceCity #GamingReels #Shorts",
            "has_facecam": True,
            "cam_position": "mid_left",
        },
    },
    {
        "creator": "IShowSpeed",
        "event_category": "SPEED_FINAL_MISSION_24M",
        "headline": "IShowSpeed Screaming During GTA 6 Final Heist Mission (24M View Stream)",
        "stream_url": "https://www.youtube.com/watch?v=OIeLbmyraRQ",
        "stream_timestamp_offset": "01:18:10",
        "section_range": "*01:18:10-01:19:20",
        "viral_hook": "SPEED DURING GTA 6 FINAL MISSION HEIST 💀🔥",
        "priority": 96,
        "metadata_json": {
            "tags": ["IShowSpeed", "GTA6Ending", "FinalMission", "ViceCity", "GamingReels"],
            "caption": "IShowSpeed's heart rate spiked to 160 during the 24M-view GTA 6 Final Mission showdown! Wait for his reaction! 💀🔥\n\n#GTA6 #IShowSpeed #FinalMission #ViceCity #GamingReels",
            "has_facecam": True,
            "cam_position": "mid_left",
        },
    },
    {
        "creator": "IShowSpeed",
        "event_category": "SPEED_HELICOPTER_FAIL",
        "headline": "IShowSpeed Jumps Out Of Helicopter Over Vice City & Forgets Parachute",
        "stream_url": "https://www.youtube.com/watch?v=qSyo5d-dVzA",
        "stream_timestamp_offset": "02:40:10",
        "section_range": "*02:40:10-02:41:20",
        "viral_hook": "SPEED FORGOT HIS PARACHUTE IN GTA 6 💀🪂",
        "priority": 95,
        "metadata_json": {
            "tags": ["IShowSpeed", "HelicopterFail", "Parachute", "GTA6Ragdoll", "FunnyGaming"],
            "caption": "Speed jumped from 5,000 feet over Ocean Drive thinking he had a parachute equipped! The Euphoria ragdoll impact physics are brutal! 💀🤣\n\nDid Speed do this on purpose or did he really forget? Comment below! 👇\n\n#GTA6 #IShowSpeed #Speed #Helicopter #GTA6Physics #GamingReels #Funny",
            "has_facecam": True,
            "cam_position": "mid_left",
        },
    },
    {
        "creator": "IShowSpeed",
        "event_category": "SPEED_TRAILER2_HYPE",
        "headline": "IShowSpeed Loses His Mind Seeing Vice City Police & Boat Chases",
        "stream_url": "https://www.youtube.com/watch?v=E07OTlhncP0",
        "stream_timestamp_offset": "00:02:10",
        "section_range": "*00:02:10-00:03:20",
        "viral_hook": "SPEED LOSES HIS MIND AT GTA 6 ACTION 😱🔥",
        "priority": 94,
        "metadata_json": {
            "tags": ["IShowSpeed", "Speed", "GTA6Trailer2", "ViceCity", "GamingReels"],
            "caption": "IShowSpeed went completely feral breaking down every high-speed boat chase and Vice City street scene frame by frame! 🔥😱\n\nWait until his reaction at the end! 👇\n\n#GTA6 #IShowSpeed #LiveSpeedy #ViceCity #GamingReels #ReelsViral",
            "has_facecam": True,
            "cam_position": "bottom_left",
        },
    },
    {
        "creator": "IShowSpeed",
        "event_category": "SPEED_FULLGAME_CHASE",
        "headline": "IShowSpeed Stunned By Vice City Highway Drift & Police AI Chase",
        "stream_url": "https://www.youtube.com/watch?v=M2qGeO7OvHM",
        "stream_timestamp_offset": "01:12:00",
        "section_range": "*01:12:00-01:13:10",
        "viral_hook": "SPEED INSANE HIGHWAY DRIFT ESCAPE IN GTA 6 🚓💨",
        "priority": 93,
        "metadata_json": {
            "tags": ["IShowSpeed", "Speed", "HighwayChase", "GTA6", "ViceCity", "GamingReels"],
            "caption": "IShowSpeed pulled off an insane Vice City highway weave with cops boxing every exit lane! That live camera reaction is pure comedy! 🚓💨\n\nWould you survive a 5-star chase in Vice City? 👇\n\n#GTA6 #IShowSpeed #PoliceChase #ViceCity #GamingReels #Shorts",
            "has_facecam": True,
            "cam_position": "mid_left",
        },
    },
    {
        "creator": "IShowSpeed",
        "event_category": "SPEED_EASTER_EGGS_10M",
        "headline": "IShowSpeed Discovers Creepy Vice City Easter Egg In 10M View Stream",
        "stream_url": "https://www.youtube.com/watch?v=izXcd-bU72k",
        "stream_timestamp_offset": "01:05:15",
        "section_range": "*01:05:15-01:06:25",
        "viral_hook": "SPEED FOUND SECRET GTA 6 EASTER EGG (10M VIEWS) 👻🔥",
        "priority": 92,
        "metadata_json": {
            "tags": ["IShowSpeed", "EasterEgg", "GTA6Secrets", "ViceCity", "GamingReels"],
            "caption": "IShowSpeed froze mid-stream when he stumbled onto a hidden Vice City secret during his 10M-view exploration! 👻🔥\n\n#GTA6 #IShowSpeed #GTA6Secrets #ViceCity #GamingReels",
            "has_facecam": True,
            "cam_position": "mid_left",
        },
    },
    {
        "creator": "IShowSpeed",
        "event_category": "SPEED_LAUNCH_REACTION",
        "headline": "IShowSpeed Screams Over Vice City Launch Visuals & Ocean Drive",
        "stream_url": "https://www.youtube.com/watch?v=mlguGHEeVO0",
        "stream_timestamp_offset": "00:01:05",
        "section_range": "*00:01:05-00:02:15",
        "viral_hook": "SPEED REACTS TO GTA 6 LAUNCH GRAPHICS 🤯🌴",
        "priority": 91,
        "metadata_json": {
            "tags": ["IShowSpeed", "GTA6Launch", "OceanDrive", "ViceCity", "GamingReels"],
            "caption": "IShowSpeed screamed the moment Ocean Drive lit up at night in 4K! Peak hype from Speed! 🤯🌴\n\nRate these Vice City graphics out of 10! 👇\n\n#GTA6 #IShowSpeed #OceanDrive #ViceCity #GamingReels",
            "has_facecam": True,
            "cam_position": "bottom_left",
        },
    },
    {
        "creator": "Mythpat",
        "event_category": "MYTHPAT_SUPERCARS_3M",
        "headline": "Mythpat Tests Fastest Supercars Across Full Vice City Map (3.7M Views)",
        "stream_url": "https://www.youtube.com/watch?v=jSZK6H7AgBI",
        "stream_timestamp_offset": "00:52:20",
        "section_range": "*00:52:20-00:53:30",
        "viral_hook": "MYTHPAT FOUND FASTEST GTA 6 SUPERCAR 🏎️😂",
        "priority": 90,
        "metadata_json": {
            "tags": ["Mythpat", "GTA6", "Supercars", "IndianGaming", "GamingReels"],
            "caption": "Mythpat pushed Vice City's fastest supercar to top speed on the ocean highway and lost control! 🏎️😂\n\n#GTA6 #Mythpat #IndianGaming #ViceCity #GamingReels",
            "has_facecam": True,
            "cam_position": "top_right",
        },
    },
    {
        "creator": "Typical Gamer",
        "event_category": "CAR_HYDRAULICS",
        "headline": "Typical Gamer Finds Custom Lowrider With Working Hydraulics In GTA 6",
        "stream_url": "https://www.youtube.com/watch?v=3QjXNSf6keg",
        "stream_timestamp_offset": "03:05:00",
        "section_range": "*03:05:00-03:06:10",
        "viral_hook": "GTA 6 CAR HYDRAULICS & PHYSICS UNREAL 🔥🚗",
        "priority": 50,
        "already_published": True,
        "metadata_json": {
            "tags": ["TypicalGamer", "GTA6Physics", "Lowrider", "GTA6Cars", "GamingReels"],
            "caption": "Typical Gamer found a custom lowrider with working independent hydraulics in Vice City! The suspension bounces, the rims throw real sparks on the asphalt, and the physics response is 100% true to life! 🤯💨\n\nIs GTA 6 vehicle customization already better than GTA 5? Drop your thoughts below! 👇\n\n#GTA6 #TypicalGamer #GTA6Physics #Lowrider #GTA6Cars #GamingReels",
        },
    },
    {
        "creator": "Destin",
        "event_category": "HURRICANE_WEATHER",
        "headline": "Destin Witnesses Tropical Hurricane & Volumetric Rain Storm In GTA 6",
        "stream_url": "https://www.youtube.com/watch?v=SJtQRxbFvFg",
        "stream_timestamp_offset": "02:50:15",
        "section_range": "*02:50:15-02:51:25",
        "viral_hook": "GTA 6 HURRICANE WEATHER ENGINE IS UNREAL 🌪️⛈️",
        "priority": 48,
        "already_published": True,
        "metadata_json": {
            "tags": ["Destin", "Hurricane", "DynamicWeather", "GTA6Graphics", "ViceCity"],
            "caption": "Destin got caught in a category 4 tropical hurricane hitting Vice City! Volumetric rain, swaying palm trees, street puddles reflecting neon lights, and cars sliding in high winds! ⛈️🌴\n\nDid Rockstar just create the most realistic storm physics in history? Comment your thoughts! 👇\n\n#GTA6 #Destin #GTA6Graphics #Hurricane #ViceCity #GamingReels",
        },
    },
    {
        "creator": "Mythpat",
        "event_category": "5_STAR_POLICE_CHASE",
        "headline": "Mythpat 5-Star Police Chase With SWAT Helicopters & Spike Strips",
        "stream_url": "https://www.youtube.com/watch?v=LMbea5SozeM",
        "stream_timestamp_offset": "02:18:20",
        "section_range": "*02:18:20-02:19:30",
        "viral_hook": "MYTHPAT 5-STAR SWAT HELICOPTER ESCAPE 🚁🚨",
        "priority": 98,
        "metadata_json": {
            "tags": ["Mythpat", "5StarWanted", "SWAT", "PoliceChase", "ViceCity"],
            "caption": "Mythpat accidentally triggered a 5-star wanted level in downtown Vice City! Tactical police units deployed armored roadblocks, spike strips, and twin attack choppers in the most intense chase ever recorded! 🚁💥\n\nक्या आप ऐसी 5-स्टार पुलिस चेस से 1 मिनट भी बच पाते? कमेंट्स में बताओ! 👇\n\n#GTA6 #Mythpat #5StarWanted #PoliceChase #ViceCity #GamingReels",
        },
    },
    {
        "creator": "CarryisLive",
        "event_category": "STORE_ROBBERY",
        "headline": "CarryMinati Robs Gun Store In GTA 6 - Clerk Reacts Realistically",
        "stream_url": "https://www.youtube.com/watch?v=irNhWMG560k",
        "stream_timestamp_offset": "02:35:00",
        "section_range": "*02:35:00-02:36:10",
        "viral_hook": "CARRYMINATI GUN STORE ROBBERY GONE WRONG 🔫💀",
        "priority": 96,
        "metadata_json": {
            "tags": ["CarryMinati", "GunStore", "Robbery", "ViceCity", "CarryisLive"],
            "caption": "CarryMinati tried to hold up an Ammu-Nation style gun store in Vice City, but the store owner pulled a combat shotgun from under the counter and blasted him! True Florida energy! 💀😂\n\nCarry भाई के साथ ऐसा किसने एक्सपेक्ट किया था? कमेंट्स में बताओ! 👇\n\n#GTA6 #CarryMinati #CarryisLive #ViceCity #GTA6Gameplay #GamingReels",
        },
    },
    {
        "creator": "TGG",
        "event_category": "OCEAN_SHARK_ENCOUNTER",
        "headline": "TGG Goes Deep Sea Scuba Diving & Gets Attacked By Hammerhead Shark",
        "stream_url": "https://www.youtube.com/watch?v=xMXp80Cntxw",
        "stream_timestamp_offset": "03:42:00",
        "section_range": "*03:42:00-03:43:10",
        "viral_hook": "HAMMERHEAD SHARK ATTACK IN GTA 6 🦈🌊",
        "priority": 94,
        "metadata_json": {
            "tags": ["TGG", "SharkAttack", "OceanPhysics", "GTA6Water", "Gaming"],
            "caption": "Undersea wildlife in GTA 6 is terrifying! Watch this hammerhead shark ambush in deep waters while scuba diving off Vice City reef! 🦈🌊\n\nWould you explore GTA 6 ocean depths alone? Drop a comment! 👇\n\n#GTA6 #TGG #SharkAttack #GTA6Water #OceanPhysics #GamingReels",
        },
    },
    {
        "creator": "AS Gaming",
        "event_category": "SUPERCAR_TOP_SPEED",
        "headline": "First Fastest Exotic Supercar Highway Speed Test In GTA 6",
        "stream_url": "https://www.youtube.com/watch?v=u1OGXGfOEI0",
        "stream_timestamp_offset": "03:44:45",
        "section_range": "*03:44:45-03:45:55",
        "viral_hook": "FASTEST SUPERCAR IN GTA 6 (UNREAL SOUND) 🏎️🔊",
        "priority": 92,
        "metadata_json": {
            "tags": ["ASGaming", "Supercar", "ExhaustSound", "ViceCityHighway", "GTA6Cars"],
            "caption": "AS Gaming pushed Vice City's fastest hypercar to its absolute limit on the coastal freeway! The engine acoustics, doppler effect, and motion blur feel straight out of real life! 🏎️💨\n\nक्या GTA 6 का कार साउंड Forza Horizon से भी बेहतर है? कमेंट्स में अपनी राय दो! 👇\n\n#GTA6 #ASGaming #Supercar #ViceCity #GTA6Cars #GamingReels",
        },
    },
    {
        "creator": "TGG",
        "event_category": "POLICE_FACIAL_RECOGNITION",
        "headline": "Police Use Store CCTV & Facial Recognition In GTA 6",
        "stream_url": "https://www.youtube.com/watch?v=xMXp80Cntxw",
        "stream_timestamp_offset": "02:14:15",
        "section_range": "*02:14:15-02:15:25",
        "viral_hook": "GTA 6 HAS POLICE FACIAL RECOGNITION 📸🚔",
        "priority": 90,
        "metadata_json": {
            "tags": ["TGG", "CCTV", "FacialRecognition", "NextGenGaming", "GTA6"],
            "caption": "Rockstar Games added real facial recognition to store security cameras! If you commit a crime and walk past a CCTV camera, the cops instantly identify you and trigger a manhunt! 📸👮‍♂️\n\nIs this next-gen AI mechanic too realistic or pure genius? Let us know below! 👇\n\n#GTA6 #TGG #GTA6Details #GTA6AI #NextGenGaming #GamingReels",
        },
    },
    {
        "creator": "Kreek",
        "event_category": "AIRPORT_JET_HEIST",
        "headline": "First Attempt To Infiltrate Vice City Airport & Steal Jet",
        "stream_url": "https://www.youtube.com/watch?v=dy-oCN2NxfA",
        "stream_timestamp_offset": "03:19:45",
        "section_range": "*03:19:45-03:20:55",
        "viral_hook": "STEALING A JET IN GTA 6 (IMPOSSIBLE) ✈️🔥",
        "priority": 88,
        "metadata_json": {
            "tags": ["Kreek", "GTA6Airport", "StealJet", "AirDefense", "GTA6"],
            "caption": "Can you steal a commercial jet or military aircraft in GTA 6? Watch what happens when you breach the runway security perimeter at Vice City International! ✈️🤯\n\nक्या GTA 6 में प्लेन चुराना आसान है या इम्पॉसिबल? कमेंट्स में बताओ! 👇\n\n#GTA6 #Kreek #AirportHeist #ViceCity #StealJet #GamingReels",
        },
    },
    {
        "creator": "8bit Goldy",
        "event_category": "NIGHTCLUB_VIP",
        "headline": "8bit Goldy Enters Vice City Underground Nightclub In GTA 6",
        "stream_url": "https://www.youtube.com/watch?v=NdR6owrFWvA",
        "stream_timestamp_offset": "02:08:00",
        "section_range": "*02:08:00-02:09:10",
        "viral_hook": "GTA 6 UNDERGROUND NIGHTCLUB VIBES 🎧🔥",
        "priority": 86,
        "metadata_json": {
            "tags": ["8bitGoldy", "Nightclub", "ViceCityMusic", "GTA6Vibes", "Gaming"],
            "caption": "8bit Goldy discovered the underground neon nightclub in Vice City! Real club acoustics, bass reverberation, and dynamic lighting that matches the live DJ! 🎧✨\n\nक्या Vice City की नाइटलाइफ़ GTA 4 और 5 से आगे निकल गई? कमेंट में बताओ! 👇\n\n#GTA6 #8bitGoldy #Nightclub #ViceCity #GTA6Vibes #GamingReels",
        },
    },
    {
        "creator": "RakaZone Gaming",
        "event_category": "NPC_RAGDOLL_PHYSICS",
        "headline": "RakaZone Punches Florida Man NPC - Ragdoll Physics Are Unreal",
        "stream_url": "https://www.youtube.com/watch?v=GCkc4t1ZWYs",
        "stream_timestamp_offset": "01:45:15",
        "section_range": "*01:45:15-01:46:25",
        "viral_hook": "GTA 6 RAGDOLL PHYSICS ARE NEXT LEVEL 🥊💀",
        "priority": 84,
        "metadata_json": {
            "tags": ["RakaZone", "NPCFight", "Ragdoll", "FloridaMan", "GTA6"],
            "caption": "RakaZone got into a fistfight with a chaotic Florida man outside a diner! The physics, facial muscle twitches, and ragdoll weight are mind-blowing! 🥊🤣\n\nGTA 6 के hand-to-hand combat को 10 में से कितने नंबर दोगे? कमेंट करो! 👇\n\n#GTA6 #RakaZone #FloridaMan #RagdollPhysics #GTA6Combat #GamingReels",
        },
    },
    {
        "creator": "Dattrax Plays",
        "event_category": "YACHT_HEIST",
        "headline": "Dattrax Steals Multimillion Dollar Yacht & Escapes On Jet Ski",
        "stream_url": "https://www.youtube.com/watch?v=isL0EoUff1A",
        "stream_timestamp_offset": "03:30:00",
        "section_range": "*03:30:00-03:31:10",
        "viral_hook": "STEALING A BILLIONAIRE YACHT IN GTA 6 🛥️💨",
        "priority": 82,
        "metadata_json": {
            "tags": ["Dattrax", "YachtTheft", "JetSki", "WaterPhysics", "GTA6"],
            "caption": "Dattrax boarded a luxury super-yacht off Starfish Island and led the Coast Guard on a high-speed jet ski chase across the bay! 🛥️🌊\n\nक्या आपको लगता है GTA 6 का वॉटर ग्राफिक्स अब तक का सबसे बेस्ट है? कमेंट करो! 👇\n\n#GTA6 #Dattrax #YachtHeist #WaterPhysics #ViceCity #GamingReels",
        },
    },
    {
        "creator": "Dattrax Plays",
        "event_category": "ALLIGATOR_ATTACK",
        "headline": "First Florida Alligator Ambush In GTA 6 Everglades",
        "stream_url": "https://www.youtube.com/watch?v=isL0EoUff1A",
        "stream_timestamp_offset": "02:55:00",
        "section_range": "*02:55:00-02:56:10",
        "viral_hook": "FIRST ALLIGATOR ATTACK IN GTA 6 🐊💀",
        "priority": 80,
        "metadata_json": {
            "tags": ["Dattrax", "Alligator", "GTA6Wildlife", "Everglades", "FloridaMan"],
            "caption": "Dattrax ventured deep into the murky Florida Everglades at twilight, only for a massive 12-foot alligator to lunge from the swamp and drag his character under! The water physics and predator AI are terrifying! 🐊🌊\n\nGTA 6 के इस नए swamp wildlife से कौन-कौन डरेगा? कमेंट में बताओ! 👇\n\n#GTA6 #Dattrax #GTA6Wildlife #Everglades #ViceCity #GamingReels",
        },
    },
    {
        "creator": "Ducky Reloaded",
        "event_category": "FIRST_LAUNCH_GLITCH",
        "headline": "First Hilarious Day-1 Physics Glitch Discovered In GTA 6",
        "stream_url": "https://www.youtube.com/watch?v=XuYm5c0Xfs4",
        "stream_timestamp_offset": "02:40:00",
        "section_range": "*02:40:00-02:41:05",
        "viral_hook": "FIRST OFFICIAL GTA 6 GLITCH DISCOVERED 💀🤣",
        "priority": 78,
        "metadata_json": {
            "tags": ["DuckyReloaded", "GTA6Glitch", "FirstGlitch", "GTA6Funny", "Gaming"],
            "caption": "Day 1 in GTA 6 and the ragdoll collision physics went completely wild! A simple motorcycle hop launched the character into low orbit! Rockstar didn't see this coming! 🤣🚀\n\nShould Rockstar patch this glitch or leave it in for the laughs? Tell us in the comments! 👇\n\n#GTA6 #GTA6Glitch #FunnyGaming #GamingMoments #GTA6Launch #GamingReels",
        },
    },
    {
        "creator": "CarryisLive",
        "event_category": "STRIP_CLUB_NIGHTLIFE",
        "headline": "CarryMinati VIP Private Room Strip Club Experience In GTA 6",
        "stream_url": "https://www.youtube.com/watch?v=irNhWMG560k",
        "stream_timestamp_offset": "01:13:30",
        "section_range": "*01:13:20-01:14:25",
        "viral_hook": "CARRYMINATI STRIP CLUB VIP SCAM IN GTA 6 😭💸",
        "priority": 76,
        "metadata_json": {
            "tags": ["CarryMinati", "StripClub", "GTA6", "CarryisLive", "ViceCity"],
            "caption": "CarryMinati entered the Vice City strip club VIP room expecting something crazy, but the bouncers and dancer completely scammed his in-game cash! His live reaction is absolute comedy gold! 💀😂\n\nक्या Rockstar Games ने इस सीन में Carry भाई का सच में काट दिया? कमेंट्स में बताओ! 👇\n\n#GTA6 #CarryMinati #CarryisLive #ViceCity #GTA6Gameplay #GamingReels",
        },
    },
    {
        "creator": "CarryisLive",
        "event_category": "5_STAR_POLICE_CHASE",
        "headline": "CarryMinati Truck Rampage On Beach & 5-Star Police Shootout Until Wasted",
        "stream_url": "https://www.youtube.com/watch?v=irNhWMG560k",
        "stream_timestamp_offset": "07:44:00",
        "section_range": "*07:44:00-07:45:15",
        "viral_hook": "CARRYMINATI 5-STAR BEACH RAMPAGE IN GTA 6 💀🚨",
        "priority": 74,
        "metadata_json": {
            "tags": ["CarryMinati", "5StarPolice", "BeachRampage", "CarryisLive", "GTA6Wasted", "ViceCity"],
            "caption": "CarryMinati stole a massive wrecking truck, blasted through Vice City beach crowd, fought off 5-star SWAT with a hijacked cruiser, until meeting his hilarious end! Full 75s unedited madness! 💀🔥\n\nCarry भाई का ये वाला मोमेंट सबसे बेस्ट था या स्ट्रिप क्लब वाला? कमेंट्स में बताओ! 👇\n\n#GTA6 #CarryMinati #CarryisLive #BeachRampage #GTA6Gameplay #GamingReels",
        },
    },
    {
        "creator": "Mythpat",
        "event_category": "GPS_CAR_TRACKER",
        "headline": "Mythpat Discovers Secret Underground Passages & GPS Mechanics In GTA 6",
        "stream_url": "https://www.youtube.com/watch?v=LMbea5SozeM",
        "stream_timestamp_offset": "01:28:15",
        "section_range": "*01:28:15-01:29:20",
        "viral_hook": "MASSIVE SECRET MAP FOUND IN GTA 6 🗺️🤯",
        "priority": 72,
        "metadata_json": {
            "tags": ["Mythpat", "GTA6", "GPSTracker", "CarTheft", "IndianGamer"],
            "caption": "Mythpat stole an unmarked sedan in Vice City, only to discover the vehicle had a live tracking beacon sending his location directly to the tactical police unit! The detail in GTA 6's map and vehicle electronics is next level! 🚨🚗\n\nक्या आपने GTA 6 में ऐसा कोई सीक्रेट फीचर देखा? कमेंट्स में अपनी राय दो! 👇\n\n#GTA6 #Mythpat #GTA6Secrets #GTA6Map #GamingReels #ViceCity",
        },
    },
    {
        "creator": "Typical Gamer",
        "event_category": "TIRE_BLOWOUT_PHYSICS",
        "headline": "First Car Tire Detachment & Rim Grinding Physics In GTA 6",
        "stream_url": "https://www.youtube.com/watch?v=3QjXNSf6keg",
        "stream_timestamp_offset": "01:52:00",
        "section_range": "*01:52:00-01:53:10",
        "viral_hook": "FIRST TIME A TIRE POPPED OFF IN GTA 6 😱💨",
        "priority": 70,
        "metadata_json": {
            "tags": ["TypicalGamer", "GTA6Physics", "TireDetached", "CarCrash", "GTA6"],
            "caption": "GTA 6 tire physics are unbelievable! When Typical Gamer hit the curb at 120mph, the tire detached completely and the rim started grinding and showering sparks on the concrete! 🤯🔥\n\nWhat do you think about GTA 6 vehicle damage physics? Let us know! 👇\n\n#GTA6 #TypicalGamer #GTA6Physics #CarCrash #GamingReels",
        },
    },
]


class FirstTimeLedger:
    """
    Manages the 'First Time in GTA 6' event database table.
    Ensures all historic discoveries are recorded, prioritized, and tracked through publishing.
    """
    def __init__(self):
        init_db()
        try:
            self.seed_initial_catalog()
        except Exception as e:
            logger.debug(f"[FIRST_TIME_LEDGER] Auto-seed warning: {e}")

    def seed_initial_catalog(self) -> int:
        """Seeds initial historic breakthroughs if table is empty or missing newly curated items."""
        count = 0
        with get_db_session() as session:
            existing_events = {
                e.headline: e for e in session.query(FirstTimeEvent).all()
            }
            for item in SEEDED_FIRST_TIME_EVENTS:
                if item["headline"] in existing_events:
                    ev = existing_events[item["headline"]]
                    if item.get("priority", 0) != ev.priority:
                        ev.priority = item["priority"]
                    if item.get("already_published"):
                        ev.status = "PUBLISHED"
                else:
                    status = "PUBLISHED" if item.get("already_published") else "SCHEDULED"
                    ev = FirstTimeEvent(
                        creator=item["creator"],
                        event_category=item["event_category"],
                        headline=item["headline"],
                        stream_url=item["stream_url"],
                        stream_timestamp_offset=item["stream_timestamp_offset"],
                        section_range=item["section_range"],
                        viral_hook=item["viral_hook"],
                        priority=item.get("priority", 10),
                        metadata_json=item.get("metadata_json", {}),
                        status=status,
                    )
                    session.add(ev)
                    count += 1
            if count > 0:
                logger.info(f"[FIRST_TIME_LEDGER] Seeded/Updated {count} historic GTA 6 events into database.")
        return count

    def register_discovered_event(self, event_dict: Dict[str, Any]) -> Optional[str]:
        """
        Registers an autonomously discovered breakthrough event into the database
        with duplicate checking. Returns event_id if inserted, None if duplicate.
        """
        with get_db_session() as session:
            exists = session.query(FirstTimeEvent).filter_by(
                creator=event_dict["creator"],
                stream_timestamp_offset=event_dict["stream_timestamp_offset"]
            ).first()

            if exists:
                return None

            ev = FirstTimeEvent(
                creator=event_dict["creator"],
                event_category=event_dict.get("event_category", "AUTONOMOUS_DISCOVERY"),
                headline=event_dict["headline"],
                stream_url=event_dict["stream_url"],
                stream_timestamp_offset=event_dict["stream_timestamp_offset"],
                section_range=event_dict["section_range"],
                viral_hook=event_dict["viral_hook"],
                priority=event_dict.get("priority", 8),
                metadata_json=event_dict.get("metadata_json", {}),
                status=event_dict.get("status", "SCHEDULED"),
            )
            session.add(ev)
            session.flush()
            event_id = ev.id
            logger.info(f"[FIRST_TIME_LEDGER] Autonomous event registered: {ev.headline} (ID: {event_id})")
            return event_id

    def get_all_events(self) -> List[Dict[str, Any]]:
        """Returns all cataloged first-time events with current status."""
        with get_db_session() as session:
            events = session.query(FirstTimeEvent).order_by(FirstTimeEvent.priority.desc(), FirstTimeEvent.created_at_utc.asc()).all()
            return [
                {
                    "id": e.id,
                    "creator": e.creator,
                    "category": e.event_category,
                    "headline": e.headline,
                    "stream_url": e.stream_url,
                    "stream_offset": e.stream_timestamp_offset,
                    "section_range": e.section_range,
                    "viral_hook": e.viral_hook,
                    "priority": e.priority,
                    "status": e.status,
                    "rendered_clip_path": e.rendered_clip_path,
                    "metadata": e.metadata_json,
                    "created_at": e.created_at_utc.isoformat() if e.created_at_utc else None,
                }
                for e in events
            ]

    MAX_CONSECUTIVE_FAILURES = 5  # After this many failures, event goes to FAILED_PERMANENT

    def get_next_scheduled_event(self, exclude_ids: Optional[Set[str]] = None) -> Optional[Dict[str, Any]]:
        """Pulls the highest-priority SCHEDULED event from the database.
        Atomically transitions the event to PROCESSING to prevent duplicate worker pickup.
        Automatically retries failed events ONLY if failure count < MAX_CONSECUTIVE_FAILURES.
        Guarantees already published events are never picked up.
        CIRCUIT BREAKER: Events that fail 5+ times consecutively are permanently parked."""
        skip_ids = exclude_ids or set()
        with get_db_session() as session:
            # Self-healing: Unstick stale PROCESSING events where processing started > 15 minutes ago
            try:
                stale_cutoff = datetime.now(timezone.utc) - timedelta(minutes=15)
                processing_candidates = session.query(FirstTimeEvent).filter_by(status="PROCESSING").all()
                stale_count = 0
                for st in processing_candidates:
                    meta = st.metadata_json or {}
                    started_at_str = meta.get("_processing_started_at")
                    is_stale = False
                    if started_at_str:
                        try:
                            started_at = datetime.fromisoformat(started_at_str)
                            if started_at < stale_cutoff:
                                is_stale = True
                        except Exception:
                            pass
                    elif st.created_at_utc and st.created_at_utc < stale_cutoff:
                        # Fallback only if no _processing_started_at exists
                        is_stale = True

                    if is_stale:
                        st.status = "SCHEDULED"
                        stale_count += 1
                        logger.info(f"[FIRST_TIME_LEDGER] Self-healing: Reset stale PROCESSING event '{st.headline}'")
                if stale_count > 0:
                    session.commit()
            except Exception as _stuck_err:
                logger.debug(f"[FIRST_TIME_LEDGER] Stale reset note: {_stuck_err}")

            candidates = session.query(FirstTimeEvent).filter_by(status="SCHEDULED").order_by(FirstTimeEvent.priority.desc(), FirstTimeEvent.created_at_utc.asc()).all()
            for cand in candidates:
                if cand.id in skip_ids:
                    continue
                # If already published has media_id in metadata, mark published and skip
                if cand.metadata_json and cand.metadata_json.get("media_id"):
                    cand.status = "PUBLISHED"
                    continue
                # Skip events that have been permanently failed
                if cand.metadata_json and cand.metadata_json.get("_perm_failed"):
                    cand.status = "FAILED_PERMANENT"
                    continue
                
                # Atomically mark PROCESSING so no other worker picks up this event simultaneously
                cand.status = "PROCESSING"
                cand_meta = dict(cand.metadata_json or {})
                cand_meta["_processing_started_at"] = datetime.now(timezone.utc).isoformat()
                cand.metadata_json = cand_meta
                session.commit()

                return {
                    "id": cand.id,
                    "creator": cand.creator,
                    "category": cand.event_category,
                    "headline": cand.headline,
                    "stream_url": cand.stream_url,
                    "stream_offset": cand.stream_timestamp_offset,
                    "section_range": cand.section_range,
                    "viral_hook": cand.viral_hook,
                    "metadata": cand.metadata_json or {},
                }

            # Automatic self-healing recovery: retry ALL events that failed due to previous transient errors (proxy block, OOM, etc.)
            # as long as failure count is below threshold (circuit breaker)
            failed_candidates = session.query(FirstTimeEvent).filter(
                FirstTimeEvent.status == "FAILED"
            ).order_by(FirstTimeEvent.priority.desc(), FirstTimeEvent.created_at_utc.asc()).all()
            for cand in failed_candidates:
                if cand.id in skip_ids:
                    continue
                if cand.metadata_json and cand.metadata_json.get("media_id"):
                    cand.status = "PUBLISHED"
                    continue
                # CIRCUIT BREAKER: Check consecutive failure count
                meta = cand.metadata_json or {}
                fail_count = meta.get("_consecutive_failures", 0)
                if fail_count >= self.MAX_CONSECUTIVE_FAILURES:
                    # Park this event permanently
                    logger.warning(f"[FIRST_TIME_LEDGER] CIRCUIT BREAKER: Event '{cand.headline}' failed {fail_count}x — parked as FAILED_PERMANENT")
                    new_meta = dict(meta)
                    new_meta["_perm_failed"] = True
                    cand.metadata_json = new_meta
                    cand.status = "FAILED_PERMANENT"
                    continue
                # Safe to retry — mark PROCESSING atomically
                cand.status = "PROCESSING"
                cand_meta = dict(cand.metadata_json or {})
                cand_meta["_processing_started_at"] = datetime.now(timezone.utc).isoformat()
                cand.metadata_json = cand_meta
                session.commit()
                logger.info(f"[FIRST_TIME_LEDGER] Self-healing retry (attempt {fail_count+1}/{self.MAX_CONSECUTIVE_FAILURES}): {cand.headline}")
                return {
                    "id": cand.id,
                    "creator": cand.creator,
                    "category": cand.event_category,
                    "headline": cand.headline,
                    "stream_url": cand.stream_url,
                    "stream_offset": cand.stream_timestamp_offset,
                    "section_range": cand.section_range,
                    "viral_hook": cand.viral_hook,
                    "metadata": cand.metadata_json or {},
                }
        return None

    def update_event_status(
        self,
        event_id: str,
        status: str,
        clip_path: Optional[str] = None,
        extra_metadata: Optional[Dict[str, Any]] = None,
    ):
        """Updates event status in database (e.g. RENDERED, PUBLISHED, SKIPPED_DEDUP).
        Tracks consecutive failures for the circuit breaker."""
        with get_db_session() as session:
            ev = session.query(FirstTimeEvent).filter_by(id=event_id).first()
            if ev:
                ev.status = status
                if clip_path:
                    ev.rendered_clip_path = clip_path
                meta = dict(ev.metadata_json or {})
                if extra_metadata:
                    meta.update(extra_metadata)
                if status == "FAILED":
                    meta["_consecutive_failures"] = meta.get("_consecutive_failures", 0) + 1
                    ev.metadata_json = meta
                    fail_count = meta["_consecutive_failures"]
                    logger.info(f"[FIRST_TIME_LEDGER] Event {event_id} failed (attempt #{fail_count}). Circuit breaker triggers at {self.MAX_CONSECUTIVE_FAILURES}.")
                elif status in ("PUBLISHED", "SKIPPED_DEDUP"):
                    meta.pop("_consecutive_failures", None)
                    meta.pop("_perm_failed", None)
                    ev.metadata_json = meta
                elif extra_metadata:
                    ev.metadata_json = meta
                logger.info(f"[FIRST_TIME_LEDGER] Event {event_id} status updated to {status}")

    def import_state(self, state_path) -> int:
        """Restores persisted publish/failure/discovery state from JSON ledger across CI runs."""
        import json
        from pathlib import Path
        p = Path(state_path)
        if not p.exists():
            return 0
        try:
            payload = json.loads(p.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning(f"[FIRST_TIME_LEDGER] Failed to read state file {p}: {exc}")
            return 0

        entries = payload.get("events", []) if isinstance(payload, dict) else []
        restored = 0
        with get_db_session() as session:
            by_headline = {e.headline: e for e in session.query(FirstTimeEvent).all()}
            for rec in entries:
                hl = rec.get("headline")
                if not hl:
                    continue
                status = rec.get("status", "SCHEDULED")
                meta = dict(rec.get("metadata_json") or {})
                if hl in by_headline:
                    ev = by_headline[hl]
                    # Only apply non-default or failure/publish metadata so catalog defaults still work
                    if status in ("PUBLISHED", "FAILED", "FAILED_PERMANENT", "SKIPPED_DEDUP"):
                        ev.status = status
                    existing_meta = dict(ev.metadata_json or {})
                    for k in ("_consecutive_failures", "_perm_failed", "media_id", "permalink"):
                        if k in meta:
                            existing_meta[k] = meta[k]
                    ev.metadata_json = existing_meta
                    restored += 1
                else:
                    # Restore scavenger-discovered event
                    ev = FirstTimeEvent(
                        creator=rec.get("creator", "Streamer"),
                        event_category=rec.get("event_category", "AUTONOMOUS_DISCOVERY"),
                        headline=hl,
                        stream_url=rec.get("stream_url", ""),
                        stream_timestamp_offset=rec.get("stream_timestamp_offset", "00:05:00"),
                        section_range=rec.get("section_range", "*00:05:00-00:06:05"),
                        viral_hook=rec.get("viral_hook"),
                        priority=rec.get("priority", 10),
                        metadata_json=meta,
                        status=status if status != "PROCESSING" else "SCHEDULED",
                    )
                    session.add(ev)
                    by_headline[hl] = ev
                    restored += 1
        logger.info(f"[FIRST_TIME_LEDGER] Imported {restored} persisted state entries from {p}")
        return restored

    def export_state(self, state_path) -> int:
        """Exports publish/failure/scavenger state to JSON so GitHub Actions persists history without binary DB churn."""
        import json
        from pathlib import Path
        p = Path(state_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        seeded_headlines = {e["headline"] for e in SEEDED_FIRST_TIME_EVENTS}
        records = []
        with get_db_session() as session:
            events = session.query(FirstTimeEvent).order_by(FirstTimeEvent.headline.asc()).all()
            for ev in events:
                meta = dict(ev.metadata_json or {})
                # Normalize PROCESSING back to SCHEDULED if a run crashed mid-flight
                out_status = "SCHEDULED" if ev.status == "PROCESSING" else ev.status
                is_discovered = ev.headline not in seeded_headlines
                is_non_default = out_status in ("PUBLISHED", "FAILED", "FAILED_PERMANENT", "SKIPPED_DEDUP")
                if not is_discovered and not is_non_default:
                    continue
                rec = {
                    "headline": ev.headline,
                    "creator": ev.creator,
                    "event_category": ev.event_category,
                    "stream_url": ev.stream_url,
                    "stream_timestamp_offset": ev.stream_timestamp_offset,
                    "section_range": ev.section_range,
                    "viral_hook": ev.viral_hook,
                    "priority": ev.priority,
                    "status": out_status,
                    "metadata_json": meta if is_discovered else {
                        k: meta[k] for k in ("_consecutive_failures", "_perm_failed", "media_id", "permalink") if k in meta
                    },
                }
                records.append(rec)
        atomic_write_json = None
        try:
            from src.core.resilience import atomic_write_json as _awj
            atomic_write_json = _awj
        except Exception:
            pass
        if atomic_write_json is not None:
            atomic_write_json(p, {"events": records})
        else:
            p.write_text(json.dumps({"events": records}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return len(records)
