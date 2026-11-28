import json
d=json.load(open('dl_research/nycha_boundaries.json'))
def geo(names):
    polys=[]
    for x in d:
        if x.get('developmen') in names and x.get('the_geom'):
            for p in x['the_geom']['coordinates']: polys.append(p[0])
    if not polys: return None
    pts=[q for p in polys for q in p]
    lat=sum(q[1] for q in pts)/len(pts); lon=sum(q[0] for q in pts)/len(pts)
    big=max(polys,key=len)
    return round(lat,4),round(lon,4),[[round(q[1],6),round(q[0],6)] for q in big]
V="https://www.yahoo.com/news/bronx-gang-members-indicted-posting-183500991.html"
R=[]
def add(b,rank,name,short,nb,names,ev,src,fallback=None):
    g=geo(names) if names else None
    if g: lat,lon,bd=g; cs="NYC Open Data (phvi-damg)"
    elif fallback: lat,lon=fallback[:2]; bd=None; cs=fallback[2]
    else: lat=lon=bd=None; cs="none found"
    R.append(dict(borough=b,rank=rank,name=name,short=short,neighborhood=nb,lat=lat,lon=lon,evidence=ev,sources=src,boundary=bd,coord_source=cs))
add("Bronx",1,"Patterson Houses","Patterson","Mott Haven",["PATTERSON"],"medium",[V])
add("Bronx",2,"Melrose Houses","Melrose","Melrose",["MELROSE"],"medium",[V])
add("Bronx",3,"Eastchester Gardens","Eastchester Gardens","Eastchester/Edenwald",None,"medium",["https://vice.com/en/article/inside-the-nypds-war-against-drill-rap"],(40.8703,-73.8523,"OSM"))
add("Bronx",4,"Edenwald Houses","Edenwald","Eastchester/Edenwald",None,"weak",["https://en.wikipedia.org/wiki/Edenwald_Houses"],(40.8860,-73.8450,"OSM"))
add("Bronx",5,"Highbridge Gardens","Highbridge","Highbridge",["HIGHBRIDGE GARDENS"],"weak",["https://www.fox5ny.com/news/drill-rap-bust-bronx"])
add("Bronx",6,"Andrew Jackson Houses","Jackson","South Bronx (Melrose)",["JACKSON"],"weak",["https://www.yahoo.com/news/brooklyn-drill-never-hotter-rise-143030027.html"])
add("Brooklyn",1,"Van Dyke Houses","Van Dyke","Brownsville",["VAN DYKE I","VAN DYKE II"],"medium",["https://www.yahoo.com/entertainment/articles/drill-rapper-18-slain-outside-025100392.html"])
add("Brooklyn",2,"Langston Hughes Houses","Langston Hughes","Brownsville",None,"medium",["https://allhiphop.com/?p=6130416"])
add("Brooklyn",3,"Marcus Garvey Village","Garvey / Marcus Garvey Houses","Brownsville",["GARVEY (GROUP A)"],"weak",["https://lowellstern.substack.com/p/brooklyn-drill-1-the-best-music-even"])
add("Brooklyn",4,"Marcy Houses","Marcy","Bedford-Stuyvesant/Williamsburg border",["MARCY"],"weak",["https://www.hotnewhiphop.com/256494-drake-spotted-filming-music-video-in-jay-zs-old-brooklyn-neighbourhood-news"])
add("Queens",1,"Queensbridge Houses (North/South)","Queensbridge","Long Island City",["QUEENSBRIDGE NORTH","QUEENSBRIDGE SOUTH"],"weak",["https://qns.com/2021/08/queens-da-takes-down-reputed-gang-networks-in-queensbridge-and-ravenswood/"])
add("Queens",2,"Ravenswood Houses","Ravenswood","Long Island City",["RAVENSWOOD"],"weak",["https://qns.com/2021/08/queens-da-takes-down-reputed-gang-networks-in-queensbridge-and-ravenswood/"])
with open('work/drill_projects.json','w') as f:
    f.write("[\n"+",\n".join(json.dumps(r) for r in R)+"\n]\n")
for r in R: print(r['borough'],r['rank'],r['name'],r['lat'],r['lon'],r['evidence'],r['coord_source'])
