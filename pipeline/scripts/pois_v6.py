"""RP spots for version 6: the version 4 list, with New Jersey cut down to rich people's houses, civilian
spots and events. A latitude of "@stadium" or "@lot" means the spot sits at the stadium the layout built."""
from pois_v4 import POIS as _V4, SAFE_CATS, SAFE_WORDS  # noqa: F401

DROP = {"Journal Square"}
NJ = [
    # rich people's houses
    ("estates", "Palisades estates (Alpine and Englewood Cliffs sites)", 40.9550, -73.9250, "Gated mansions on the cliffs: where rappers, athletes and bosses live"),
    ("estates", "Saddle River estates", 41.0200, -74.1000, "Big lots, long driveways and pools"),
    ("estates", "Cliff-top high-rises, Fort Lee", 40.8470, -73.9670, "Co-op towers looking straight at Manhattan"),
    ("estates", "Riverfront condos, Edgewater", 40.8270, -73.9790, "Luxury apartments on the water"),
    ("estates", "Waterfront condos, Port Imperial", 40.7800, -74.0110, "Luxury apartments on the water"),
    ("estates", "Exchange Place condo towers", 40.7163, -74.0335, "Glass towers facing downtown"),
    # civilian spots
    ("street", "Washington Street, Hoboken", 40.7440, -74.0290, "Bars, restaurants and brunch spots"),
    ("street", "Koreatown, Fort Lee", 40.8502, -73.9738, "Korean barbecue, karaoke and bakeries"),
    ("street", "Japanese market and food hall, Edgewater", 40.8186, -73.9871, ""),
    ("street", "Riverside mall, Newport", 40.7272, -74.0379, "Shopping by the PATH station"),
    ("college", "Tech university (Stevens site)", 40.7449, -74.0256, "Engineering school on the Hoboken cliff"),
    ("transport", "Hoboken terminal, trains and ferries", 40.7353, -74.0275, ""),
    ("transport", "Ferry terminal, Weehawken", 40.7770, -74.0130, "Ferry to Midtown; ferry captain jobs"),
    ("tourism", "Skyline lookout, Weehawken", 40.7660, -74.0180, "The postcard view: photos, proposals and music videos"),
    ("tourism", "Science museum, Liberty State Park", 40.7081, -74.0552, "Museum staff and school trips"),
    ("tourism", "Bridge park and lookout, Fort Lee", 40.8517, -73.9625, ""),
    # events
    ("culture", "Festival lawn, Liberty State Park", 40.7020, -74.0560, "Concerts, festivals and Fourth of July fireworks"),
    ("culture", "Old rail terminal, events and weddings", 40.7069, -74.0300, ""),
    ("culture", "Hoboken waterfront and piers", 40.7377, -74.0270, "Fireworks viewing, summer movies, pickup games"),
    ("culture", "Stadium (Meadowlands site)", "@stadium", None, "Football, concerts and the biggest events on the server"),
    ("culture", "Concert arena (Meadowlands site)", "@arena", None, "Concerts, boxing and fight nights"),
    ("cars", "Stadium lots", "@lot", None, "Tailgates and car meets"),
]
POIS = [p for p in _V4 if p[1] not in DROP] + NJ
