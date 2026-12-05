// mapstudy: study how vanilla GTA V (Enhanced) builds its map pieces (terrain tiles, roads, bridges, rail, walls).
// Read-only on the game archives; writes reference material for our own generator (nothing is redistributed).
//
//   mapstudy.exe <gta folder> <out dir> <archetype names | @list.txt>
//     <out>/xml/<name>.ydr.xml   full CodeWalker XML of the drawable (shaders, params, vertex layout, geometry)
//     <out>/study.json           per name: archetype (bbox, lodDist, flags, txd), texture list (size/format),
//                                world placements (ymap, position, rotation, lodDist, lod level, parent) and, per
//                                area prefix, static collision (ybn) material/polygon counts.
// Build: build.cmd (exe next to CodeWalker.Core.dll).
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading;
using System.Web.Script.Serialization;
using CodeWalker.GameFiles;
using SharpDX;

public static class MapStudy
{
    static GameFileCache cache;
    static void Log(string s) { Console.WriteLine("[mapstudy] " + s); Console.Out.Flush(); }

    static T Wait<T>(Func<T> get, double seconds) where T : class
    {
        var until = DateTime.UtcNow.AddSeconds(seconds);
        while (true)
        {
            var v = get();
            if (v != null || DateTime.UtcNow > until) return v;
            if (!cache.ContentThreadProc()) Thread.Sleep(2);
        }
    }
    static double[] V(Vector3 v) { return new double[] { Math.Round(v.X, 3), Math.Round(v.Y, 3), Math.Round(v.Z, 3) }; }
    static double[] V4(Vector4 v) { return new double[] { Math.Round(v.X, 5), Math.Round(v.Y, 5), Math.Round(v.Z, 5), Math.Round(v.W, 5) }; }

    static string Prefix(string name)
    {
        // area prefix = first two underscore tokens (id1_34_bridge -> id1_34); ch3_railway_01 -> ch3_railway
        var t = name.Split('_');
        return t.Length >= 2 ? t[0] + "_" + t[1] : name;
    }

    public static int Main(string[] args)
    {
        if (args.Length < 3) { Console.WriteLine("usage: mapstudy <gta> <out> <names...|@file>"); return 2; }
        string gta = args[0], outDir = args[1];
        Directory.CreateDirectory(Path.Combine(outDir, "xml"));
        var names = new List<string>();
        foreach (var a in args.Skip(2))
        {
            if (a.StartsWith("@")) names.AddRange(File.ReadAllLines(a.Substring(1)).Select(l => l.Trim()).Where(l => l != "" && !l.StartsWith("#")));
            else names.Add(a.Trim());
        }
        names = names.Select(n => n.ToLowerInvariant()).Distinct().ToList();
        foreach (var n in names) JenkIndex.Ensure(n);

        cache = new GameFileCache(2L * 1024 * 1024 * 1024, 60.0, gta, true, "", false, "");
        GTA5Keys.LoadFromPath(gta, true, null);
        cache.Init(s => { }, e => Log("cache err: " + e));
        try { BoundsMaterialTypes.Init(cache); } catch (Exception ex) { Log("material names: " + ex.Message); }
        Log("cache ready");
        if (names.Count == 2 && names[0] == "--extract")
        {
            // read-only copy of one archive file (schema reference), e.g. update\update.rpf\common\data\levels\gta5\water.xml
            var bytes = cache.RpfMan.GetFileData(names[1]);
            if (bytes == null) { Log("not found: " + names[1]); return 1; }
            File.WriteAllBytes(Path.Combine(outDir, Path.GetFileName(names[1])), bytes);
            Log("extracted " + names[1] + " (" + bytes.Length + " bytes)");
            return 0;
        }
        if (names.Count == 1 && names[0] == "--materials")
        {
            // materials.dat index -> name table (collision material indices used by our ybn writers)
            var lines = new List<string>();
            for (int i = 0; i < 256; i++)
            {
                var t = new BoundsMaterialType(); t.Index = (byte)i;
                string nm = null;
                try { nm = BoundsMaterialTypes.GetMaterialName(t); } catch { }
                if (!string.IsNullOrEmpty(nm)) lines.Add(i + "\t" + nm);
            }
            File.WriteAllLines(Path.Combine(outDir, "materials.tsv"), lines);
            Log("wrote materials.tsv (" + lines.Count + ")");
            return 0;
        }

        var result = new Dictionary<string, object>();
        var wanted = new HashSet<uint>(names.Select(n => JenkHash.GenHash(n)));
        var prefixes = new HashSet<string>(names.Select(Prefix));

        // ---- drawables + archetypes
        var per = new Dictionary<string, object>();
        foreach (var name in names)
        {
            var rec = new Dictionary<string, object>();
            per[name] = rec;
            try { Study(name, outDir, rec); }
            catch (Exception ex) { rec["error"] = ex.Message; Log(name + ": " + ex.Message); }
        }
        result["archetypes"] = per;

        // ---- placements + static collision for the area prefixes
        var places = new Dictionary<string, List<object>>();
        var coll = new Dictionary<string, object>();
        foreach (var rpf in cache.RpfMan.AllRpfs)
        {
            if (rpf.AllEntries == null) continue;
            foreach (var e in rpf.AllEntries)
            {
                var fe = e as RpfFileEntry;
                if (fe == null) continue;
                string nl = fe.NameLower;
                bool ymap = nl.EndsWith(".ymap"), ybn = nl.EndsWith(".ybn");
                if (!ymap && !ybn) continue;
                string stem = nl.Substring(0, nl.Length - (ymap ? 5 : 4));
                string hit = prefixes.FirstOrDefault(p => stem.StartsWith(p) || stem.StartsWith("hi@" + p));
                if (hit == null) continue;
                try
                {
                    if (ymap)
                    {
                        var y = cache.RpfMan.GetFile<YmapFile>(fe);
                        if (y == null || y.AllEntities == null) continue;
                        for (int i = 0; i < y.AllEntities.Length; i++)
                        {
                            var ce = y.AllEntities[i].CEntityDef;
                            if (!wanted.Contains(ce.archetypeName.Hash)) continue;
                            string an = JenkIndex.TryGetString(ce.archetypeName.Hash);
                            List<object> lst;
                            if (!places.TryGetValue(an, out lst)) { lst = new List<object>(); places[an] = lst; }
                            lst.Add(new Dictionary<string, object> {
                                { "ymap", fe.Path }, { "position", V(ce.position) }, { "rotation", V4(ce.rotation) },
                                { "lodDist", ce.lodDist }, { "childLodDist", ce.childLodDist }, { "lodLevel", ce.lodLevel.ToString() },
                                { "parentIndex", ce.parentIndex }, { "flags", ce.flags }, { "priority", ce.priorityLevel.ToString() } });
                        }
                    }
                    else
                    {
                        var y = cache.RpfMan.GetFile<YbnFile>(fe);
                        if (y == null || y.Bounds == null) continue;
                        coll[fe.Path] = CollisionStats(y.Bounds, hit);
                    }
                }
                catch (Exception ex) { Log(fe.Path + ": " + ex.Message); }
            }
        }
        result["placements"] = places;
        result["collision"] = coll;
        var ser = new JavaScriptSerializer(); ser.MaxJsonLength = int.MaxValue;
        File.WriteAllText(Path.Combine(outDir, "study.json"), ser.Serialize(result));
        Log("done: " + names.Count + " names, " + places.Count + " placed, " + coll.Count + " collision files");
        return 0;
    }

    static void Study(string name, string outDir, Dictionary<string, object> rec)
    {
        uint hash = JenkHash.GenHash(name);
        var arch = cache.GetArchetype(hash);
        if (arch == null) { rec["found"] = false; Log(name + ": no archetype"); return; }
        var b = arch._BaseArchetypeDef;
        rec["found"] = true;
        rec["bb_min"] = V(arch.BBMin); rec["bb_max"] = V(arch.BBMax);
        rec["lodDist"] = arch.LodDist; rec["flags"] = b.flags; rec["specialAttribute"] = b.specialAttribute;
        rec["hdTextureDist"] = b.hdTextureDist;
        rec["txd"] = arch.TextureDict.ToString(); rec["drawableDict"] = arch.DrawableDict.ToString();
        rec["assetType"] = b.assetType.ToString();
        rec["ytyp"] = arch.Ytyp != null && arch.Ytyp.RpfFileEntry != null ? arch.Ytyp.RpfFileEntry.Path : "";

        string xml = null, fn;
        var ydr = cache.GetYdr(hash);
        if (ydr != null)
        {
            Wait(() => ydr.Loaded ? ydr : null, 60);
            if (ydr.Loaded) { xml = MetaXml.GetXml(ydr, out fn, ""); rec["source"] = ydr.RpfFileEntry != null ? ydr.RpfFileEntry.Path : "ydr"; }
        }
        if (xml == null && arch.DrawableDict.Hash != 0)
        {
            var ydd = cache.GetYdd(arch.DrawableDict.Hash);
            if (ydd != null)
            {
                Wait(() => ydd.Loaded ? ydd : null, 60);
                if (ydd.Loaded) { xml = MetaXml.GetXml(ydd, out fn, ""); rec["source"] = "ydd:" + (ydd.RpfFileEntry != null ? ydd.RpfFileEntry.Path : ""); }
            }
        }
        if (xml == null)
        {
            var yft = cache.GetYft(hash);
            if (yft != null)
            {
                Wait(() => yft.Loaded ? yft : null, 60);
                if (yft.Loaded) { xml = MetaXml.GetXml(yft, out fn, ""); rec["source"] = "yft"; }
            }
        }
        if (xml != null)
        {
            File.WriteAllText(Path.Combine(outDir, "xml", name + ".xml"), xml);
            rec["xml_bytes"] = xml.Length;
        }
        else rec["xml"] = "not found";

        if (arch.TextureDict.Hash != 0)
        {
            var ytd = cache.GetYtd(arch.TextureDict.Hash);
            if (ytd != null)
            {
                Wait(() => ytd.Loaded ? ytd : null, 30);
                if (ytd.TextureDict != null && ytd.TextureDict.Textures != null && ytd.TextureDict.Textures.data_items != null)
                    rec["txd_textures"] = ytd.TextureDict.Textures.data_items.Select(t => (object)new Dictionary<string, object> {
                        { "name", t.Name }, { "w", (int)t.Width }, { "h", (int)t.Height }, { "mips", (int)t.Levels }, { "format", t.Format.ToString() } }).ToList();
            }
        }
        Log(name + ": " + (xml != null ? "xml " + xml.Length / 1024 + " KB" : "no drawable"));
    }

    static Dictionary<string, object> CollisionStats(Bounds root, string prefix)
    {
        var st = new Dictionary<string, object>();
        var mats = new Dictionary<string, int>();
        int polys = 0, verts = 0, kids = 0;
        var stack = new Stack<Bounds>();
        stack.Push(root);
        var types = new Dictionary<string, int>();
        while (stack.Count > 0)
        {
            var b = stack.Pop();
            string tn = b.GetType().Name;
            int c; types.TryGetValue(tn, out c); types[tn] = c + 1;
            var comp = b as BoundComposite;
            if (comp != null && comp.Children != null && comp.Children.data_items != null)
            {
                foreach (var ch in comp.Children.data_items) if (ch != null) stack.Push(ch);
                continue;
            }
            var g = b as BoundGeometry;
            if (g == null) continue;
            kids++;
            verts += g.Vertices != null ? g.Vertices.Length : 0;
            if (g.Polygons == null) continue;
            foreach (var p in g.Polygons)
            {
                polys++;
                string mn;
                mn = p.Material.Type.Index.ToString();
                try { var nm = BoundsMaterialTypes.GetMaterialName(p.Material.Type); if (!string.IsNullOrEmpty(nm)) mn = nm; } catch { }
                int k; mats.TryGetValue(mn, out k); mats[mn] = k + 1;
            }
        }
        st["prefix"] = prefix; st["bbMin"] = V(root.BoxMin); st["bbMax"] = V(root.BoxMax);
        st["geometry_children"] = kids; st["polygons"] = polys; st["vertices"] = verts; st["materials"] = mats; st["bound_types"] = types;
        return st;
    }
}
