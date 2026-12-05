// cw_compile: CodeWalker.Core XML -> RAGE binary compiler + round-trip smoke validator (Phase 0, our own tool).
// C# 5 (.NET Framework csc), built by build.cmd against the local CodeWalker.Core.dll.
//
//   cw_compile.exe compile <xml_dir> <out_dir> <report.json> [--gen9]
//       *.ydr.xml / *.ybn.xml -> .ydr / .ybn   (XmlMeta.GetYdrData / GetYbnData)
//       *.ytd.xml (+ .dds next to it) -> .ytd    (XmlMeta.GetYtdData)
//       *.ytyp.xml / *.ymap.xml -> .ytyp / .ymap (XmlMeta.GetRSCData)
//       then reloads every binary and checks: no exceptions; per geometry vertices < 65535 and index values <
//       vertex count; no NaN/Inf; 0 degenerate collision tris; BVH present and covering every polygon; bounds
//       enclose the geometry; ymap entity + streaming extents enclose every entity's archetype box.
//       Exit code 0 only when every check passes.
//   cw_compile.exe toxml <file.ydr|ybn|ytyp|ymap> <out.xml> [--gen9]
//       reference dump of an existing binary (used to confirm the XML schema).
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Web.Script.Serialization;
using System.Xml;
using CodeWalker.GameFiles;
using SharpDX;

public static class CwCompile
{
    const float DegenerateArea = 1e-4f;   // m^2
    const float BoundsSlack = 0.05f;      // m, quantisation slack when checking enclosure

    public static int Main(string[] args)
    {
        bool gen9 = args.Contains("--gen9");
        var pos = args.Where(a => !a.StartsWith("--")).ToArray();
        RpfManager.IsGen9 = gen9;
        try
        {
            if (pos.Length >= 3 && pos[0] == "toxml") return ToXml(pos[1], pos[2]);
            if (pos.Length >= 3 && pos[0] == "dump") return Dump(pos.Skip(1).Take(pos.Length - 2).ToArray(), pos[pos.Length - 1]);
            if (pos.Length >= 4 && pos[0] == "compile") return Compile(pos[1], pos[2], pos[3], gen9);
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine("FATAL " + ex);
            return 3;
        }
        Console.Error.WriteLine("usage: cw_compile compile <xml_dir> <out_dir> <report.json> [--gen9] | toxml <file> <out.xml> [--gen9]");
        return 2;
    }

    static T NewFile<T>(string path) where T : GameFile, new()
    {
        string name = Path.GetFileName(path);
        T f = new T();
        var e = new RpfResourceFileEntry();
        e.Name = name;
        e.NameLower = name.ToLowerInvariant();
        e.ShortNameHash = JenkHash.GenHash(Path.GetFileNameWithoutExtension(name).ToLowerInvariant());
        f.RpfFileEntry = e;
        f.Name = name;
        f.FilePath = path;
        JenkIndex.Ensure(Path.GetFileNameWithoutExtension(name).ToLowerInvariant());
        return f;
    }

    static int ToXml(string path, string outXml)
    {
        var data = File.ReadAllBytes(path);
        string ext = Path.GetExtension(path).ToLowerInvariant();
        string fn;
        string xml;
        string folder = Path.GetDirectoryName(Path.GetFullPath(outXml));
        if (ext == ".ydr") { var f = NewFile<YdrFile>(path); f.Load(data); xml = MetaXml.GetXml(f, out fn, folder); }
        else if (ext == ".ybn") { var f = NewFile<YbnFile>(path); f.Load(data); xml = MetaXml.GetXml(f, out fn); }
        else if (ext == ".ytyp") { var f = NewFile<YtypFile>(path); f.Load(data); xml = MetaXml.GetXml(f, out fn); }
        else if (ext == ".ymap") { var f = NewFile<YmapFile>(path); f.Load(data); xml = MetaXml.GetXml(f, out fn); }
        else throw new Exception("unsupported " + ext);
        File.WriteAllText(outXml, xml);
        Console.WriteLine("wrote " + outXml);
        return 0;
    }

    // ------------------------------------------------------------------------------------------ dump
    // dump <file.ydr|file.ybn ...> <out_dir>: reload each compiled binary through CodeWalker and write the mesh it
    // actually contains as <out_dir>/<file>.bin (little endian):
    //   int32 kind (1 = ydr, 2 = ybn), int32 parts; per part: int32 tag (ydr shader index / ybn child index),
    //   int32 nv, int32 nt, nv * 3 float32 positions (ydr: drawable-local; ybn: world), nt * 3 int32 indices,
    //   nt int32 per-triangle tag (ydr: shader index; ybn: materials.dat index).
    static int Dump(string[] files, string outDir)
    {
        Directory.CreateDirectory(outDir);
        foreach (var path in files)
        {
            var data = File.ReadAllBytes(path);
            string ext = Path.GetExtension(path).ToLowerInvariant();
            using (var bw = new BinaryWriter(File.Create(Path.Combine(outDir, Path.GetFileName(path) + ".bin"))))
            {
                if (ext == ".ydr")
                {
                    var f = NewFile<YdrFile>(path); f.Load(data);
                    var geos = new List<DrawableGeometry>();
                    foreach (var m in f.Drawable.DrawableModels.High) if (m.Geometries != null) geos.AddRange(m.Geometries);
                    bw.Write(1); bw.Write(geos.Count);
                    foreach (var g in geos)
                    {
                        var vd = g.VertexBuffer.Data1; var idx = g.IndexBuffer.Indices;
                        int nt = idx.Length / 3;
                        bw.Write((int)g.ShaderID); bw.Write(vd.VertexCount); bw.Write(nt);
                        for (int v = 0; v < vd.VertexCount; v++) { var p = vd.GetVector3(v, 0); bw.Write(p.X); bw.Write(p.Y); bw.Write(p.Z); }
                        foreach (var i in idx) bw.Write((int)i);
                        for (int t = 0; t < nt; t++) bw.Write((int)g.ShaderID);
                    }
                }
                else if (ext == ".ybn")
                {
                    var f = NewFile<YbnFile>(path); f.Load(data);
                    var kids = new List<Bounds>();
                    var comp = f.Bounds as BoundComposite;
                    if (comp != null) kids.AddRange(comp.Children.data_items.Where(c => c != null)); else kids.Add(f.Bounds);
                    bw.Write(2); bw.Write(kids.Count);
                    int ci = 0;
                    foreach (var k in kids)
                    {
                        var geo = k as BoundGeometry;
                        var tris = geo.Polygons.OfType<BoundPolygonTriangle>().ToList();
                        bw.Write(ci++); bw.Write(geo.Vertices.Length); bw.Write(tris.Count);
                        for (int i = 0; i < geo.Vertices.Length; i++) { var p = geo.GetVertexPos(i); bw.Write(p.X); bw.Write(p.Y); bw.Write(p.Z); }
                        foreach (var t in tris) { bw.Write(t.vertIndex1); bw.Write(t.vertIndex2); bw.Write(t.vertIndex3); }
                        foreach (var t in tris) bw.Write((int)t.Material.Type.Index);
                    }
                }
                else throw new Exception("unsupported " + ext);
            }
        }
        Console.WriteLine("dumped " + files.Length + " files");
        return 0;
    }

    // ------------------------------------------------------------------------------------------ compile
    static int Compile(string xmlDir, string outDir, string reportPath, bool gen9)
    {
        Directory.CreateDirectory(outDir);
        var report = new Dictionary<string, object>();
        report["tool"] = "cw_compile (CodeWalker.Core " + typeof(YdrFile).Assembly.GetName().Version + ")";
        report["target"] = gen9 ? "gen9 (GTA V Enhanced, stream_enhanced)" : "legacy (GTA V, stream)";
        report["xml_dir"] = Path.GetFullPath(xmlDir);
        report["out_dir"] = Path.GetFullPath(outDir);
        var files = new List<object>();
        bool allOk = true;
        var archetypes = new Dictionary<uint, Archetype>();
        var ymaps = new List<KeyValuePair<string, YmapFile>>();
        var txdNames = new HashSet<string>();

        // ytyp first so ymap checks can resolve archetypes
        var order = new[] { ".ytd.xml", ".ytyp.xml", ".ydr.xml", ".ybn.xml", ".ymap.xml" };
        foreach (var suffix in order)
        {
            foreach (var xmlPath in Directory.GetFiles(xmlDir, "*" + suffix).OrderBy(p => p))
            {
                var res = new Dictionary<string, object>();
                var errors = new List<string>();
                string baseName = Path.GetFileName(xmlPath);
                baseName = baseName.Substring(0, baseName.Length - 4); // strip .xml
                string outPath = Path.Combine(outDir, baseName);
                res["xml"] = Path.GetFileName(xmlPath);
                res["binary"] = baseName;
                try
                {
                    var doc = new XmlDocument();
                    doc.Load(xmlPath);
                    byte[] data;
                    if (suffix == ".ydr.xml") data = XmlMeta.GetYdrData(doc, xmlDir);
                    else if (suffix == ".ytd.xml") data = XmlMeta.GetYtdData(doc, xmlDir);
                    else if (suffix == ".ybn.xml") data = XmlMeta.GetYbnData(doc);
                    else data = XmlMeta.GetRSCData(doc);
                    if (data == null || data.Length == 0) throw new Exception("CodeWalker returned no data");
                    File.WriteAllBytes(outPath, data);
                    res["bytes"] = data.Length;
                    var reread = File.ReadAllBytes(outPath);
                    if (suffix == ".ydr.xml") CheckYdr(outPath, reread, res, errors, txdNames);
                    else if (suffix == ".ytd.xml") CheckYtd(outPath, reread, res, errors, txdNames);
                    else if (suffix == ".ybn.xml") CheckYbn(outPath, reread, res, errors);
                    else if (suffix == ".ytyp.xml")
                    {
                        var y = NewFile<YtypFile>(outPath);
                        y.Load(reread);
                        var names = new List<object>();
                        if (y.AllArchetypes != null)
                            foreach (var a in y.AllArchetypes)
                            {
                                archetypes[a.Hash.Hash] = a;
                                names.Add(new Dictionary<string, object> {
                                    { "name", a.Name }, { "bbMin", V(a.BBMin) }, { "bbMax", V(a.BBMax) },
                                    { "bsRadius", a.BSRadius }, { "lodDist", a.LodDist } });
                                if (!Finite(a.BBMin) || !Finite(a.BBMax) || !Finite(a.BSCenter) || float.IsNaN(a.BSRadius))
                                    errors.Add("archetype " + a.Name + " has non-finite bounds");
                            }
                        res["archetypes"] = names;
                        if (names.Count == 0) errors.Add("no archetypes after reload");
                    }
                    else
                    {
                        var y = NewFile<YmapFile>(outPath);
                        y.Load(reread);
                        ymaps.Add(new KeyValuePair<string, YmapFile>(outPath, y));
                        res["entities"] = y.AllEntities == null ? 0 : y.AllEntities.Length;
                        CheckYmap(y, archetypes, res, errors);
                    }
                }
                catch (Exception ex)
                {
                    errors.Add("exception: " + ex.GetType().Name + ": " + ex.Message);
                }
                res["errors"] = errors;
                res["ok"] = errors.Count == 0;
                if (errors.Count > 0) allOk = false;
                files.Add(res);
                Console.WriteLine((errors.Count == 0 ? "OK   " : "FAIL ") + baseName + (errors.Count > 0 ? "  " + string.Join("; ", errors.Take(4)) : ""));
            }
        }
        report["files"] = files;
        report["ok"] = allOk && files.Count > 0;
        var js = new JavaScriptSerializer();
        js.MaxJsonLength = int.MaxValue;
        File.WriteAllText(reportPath, js.Serialize(report));
        return (allOk && files.Count > 0) ? 0 : 1;
    }

    static bool Finite(Vector3 v) { return !(float.IsNaN(v.X) || float.IsNaN(v.Y) || float.IsNaN(v.Z) || float.IsInfinity(v.X) || float.IsInfinity(v.Y) || float.IsInfinity(v.Z)); }
    static double[] V(Vector3 v) { return new double[] { Math.Round(v.X, 3), Math.Round(v.Y, 3), Math.Round(v.Z, 3) }; }
    static bool Inside(Vector3 p, Vector3 mn, Vector3 mx, float slack)
    {
        return p.X >= mn.X - slack && p.Y >= mn.Y - slack && p.Z >= mn.Z - slack && p.X <= mx.X + slack && p.Y <= mx.Y + slack && p.Z <= mx.Z + slack;
    }

    // ------------------------------------------------------------------------------------------ ydr
    static void CheckYtd(string path, byte[] data, Dictionary<string, object> res, List<string> errors, HashSet<string> names)
    {
        var y = NewFile<YtdFile>(path);
        y.Load(data);
        if (y.TextureDict == null || y.TextureDict.Textures == null || y.TextureDict.Textures.data_items == null) { errors.Add("no textures after reload"); return; }
        var list = new List<object>();
        foreach (var t in y.TextureDict.Textures.data_items)
        {
            names.Add(t.Name.ToLowerInvariant());
            int bytes = (t.Data != null && t.Data.FullData != null) ? t.Data.FullData.Length : 0;
            if (bytes == 0) errors.Add("texture " + t.Name + " has no pixel data");
            if (t.Width == 0 || t.Height == 0) errors.Add("texture " + t.Name + " has zero size");
            list.Add(new Dictionary<string, object> { { "name", t.Name }, { "width", (int)t.Width }, { "height", (int)t.Height },
                { "mips", (int)t.Levels }, { "format", t.Format.ToString() }, { "bytes", bytes } });
        }
        res["textures"] = list;
    }

    static void CheckYdr(string path, byte[] data, Dictionary<string, object> res, List<string> errors, HashSet<string> txdNames)
    {
        var y = NewFile<YdrFile>(path);
        y.Load(data);
        var d = y.Drawable;
        if (d == null) { errors.Add("no drawable after reload"); return; }
        res["bbMin"] = V(d.BoundingBoxMin);
        res["bbMax"] = V(d.BoundingBoxMax);
        res["bsCenter"] = V(d.BoundingCenter);
        res["bsRadius"] = Math.Round(d.BoundingSphereRadius, 3);
        if (!Finite(d.BoundingBoxMin) || !Finite(d.BoundingBoxMax) || !Finite(d.BoundingCenter) || float.IsNaN(d.BoundingSphereRadius))
            errors.Add("drawable bounds not finite");
        var models = (d.DrawableModels != null && d.DrawableModels.High != null) ? d.DrawableModels.High : new DrawableModel[0];
        var geos = new List<object>();
        long totV = 0, totT = 0;
        int nanVerts = 0, outside = 0, maxV = 0, maxI = 0;
        foreach (var m in models)
        {
            if (m.Geometries == null) continue;
            foreach (var g in m.Geometries)
            {
                int nv = g.VerticesCount;
                var vb = g.VertexBuffer;
                var vd = vb != null ? vb.Data1 : null;
                if (vd != null) nv = vd.VertexCount;
                var idx = g.IndexBuffer != null ? g.IndexBuffer.Indices : null;
                int ni = idx != null ? idx.Length : 0;
                int maxIndex = 0;
                if (idx != null) foreach (var i in idx) if (i > maxIndex) maxIndex = i;
                maxV = Math.Max(maxV, nv);
                maxI = Math.Max(maxI, ni);
                if (nv >= 65535) errors.Add("geometry with " + nv + " vertices (>= 65535)");
                if (ni >= 65535) errors.Add("geometry with " + ni + " indices (>= 65535)");
                if (idx != null && maxIndex >= nv) errors.Add("index " + maxIndex + " out of range (" + nv + " verts)");
                if (ni % 3 != 0) errors.Add("index count not a multiple of 3");
                if (vd != null)
                {
                    for (int v = 0; v < vd.VertexCount; v++)
                    {
                        var p = vd.GetVector3(v, 0);
                        if (!Finite(p)) { nanVerts++; continue; }
                        if (!Inside(p, d.BoundingBoxMin, d.BoundingBoxMax, BoundsSlack)) outside++;
                    }
                }
                totV += nv;
                totT += ni / 3;
                geos.Add(new Dictionary<string, object> {
                    { "shader", g.Shader != null ? g.Shader.Name.ToString() : "" }, { "vertices", nv }, { "indices", ni },
                    { "vertex_stride", vb != null ? (int)vb.VertexStride : 0 } });
            }
        }
        if (nanVerts > 0) errors.Add(nanVerts + " NaN/Inf vertex positions");
        if (outside > 0) errors.Add(outside + " vertices outside the drawable bounding box");
        if (geos.Count == 0) errors.Add("no geometries");
        res["models"] = models.Length;
        res["geometries"] = geos.Count;
        res["vertices"] = totV;
        res["triangles"] = totT;
        res["max_geometry_vertices"] = maxV;
        res["max_geometry_indices"] = maxI;
        res["nan_vertices"] = nanVerts;
        res["vertices_outside_bbox"] = outside;
        res["geometry_list"] = geos;
        var missing = new List<string>();
        if (d.ShaderGroup != null && d.ShaderGroup.Shaders != null && d.ShaderGroup.Shaders.data_items != null)
            foreach (var sh in d.ShaderGroup.Shaders.data_items)
                if (sh.ParametersList != null && sh.ParametersList.Parameters != null)
                    foreach (var prm in sh.ParametersList.Parameters)
                    {
                        var tb = prm.Data as TextureBase;
                        if (prm.DataType == 0 && tb != null && !string.IsNullOrEmpty(tb.Name) && txdNames.Count > 0 && !txdNames.Contains(tb.Name.ToLowerInvariant()))
                            missing.Add(tb.Name);
                    }
        if (missing.Count > 0) errors.Add("textures not in the compiled TXD: " + string.Join(", ", missing.Distinct()));
        res["textures_missing_from_txd"] = missing.Distinct().ToList();
        res["shader_group_textures"] = (d.ShaderGroup != null && d.ShaderGroup.TextureDictionary != null) ? d.ShaderGroup.TextureDictionary.Textures.data_items.Length : 0;
    }

    // ------------------------------------------------------------------------------------------ ybn
    static void CheckYbn(string path, byte[] data, Dictionary<string, object> res, List<string> errors)
    {
        var y = NewFile<YbnFile>(path);
        y.Load(data);
        var b = y.Bounds;
        if (b == null) { errors.Add("no bounds after reload"); return; }
        res["root_type"] = b.GetType().Name;
        res["bbMin"] = V(b.BoxMin);
        res["bbMax"] = V(b.BoxMax);
        var kids = new List<Bounds>();
        var comp = b as BoundComposite;
        if (comp != null)
        {
            if (comp.Children != null && comp.Children.data_items != null) kids.AddRange(comp.Children.data_items.Where(c => c != null));
            res["composite_bvh_nodes"] = (comp.BVH != null && comp.BVH.Nodes != null && comp.BVH.Nodes.data_items != null) ? comp.BVH.Nodes.data_items.Length : 0;
        }
        else kids.Add(b);
        var children = new List<object>();
        int totPolys = 0, totVerts = 0, totDegen = 0;
        var matCount = new Dictionary<string, int>();
        foreach (var k in kids)
        {
            var ch = new Dictionary<string, object>();
            ch["type"] = k.GetType().Name;
            var geo = k as BoundGeometry;
            if (geo == null) { errors.Add("child is not geometry: " + k.GetType().Name); children.Add(ch); continue; }
            int np = geo.Polygons != null ? geo.Polygons.Length : 0;
            int nv = geo.Vertices != null ? geo.Vertices.Length : 0;
            int degen = 0, nonTri = 0, nanV = 0, outside = 0;
            var mn = geo.BoxMin; var mx = geo.BoxMax;
            for (int i = 0; i < nv; i++)
            {
                var p = geo.GetVertexPos(i);
                if (!Finite(p)) { nanV++; continue; }
                if (!Inside(p, mn, mx, BoundsSlack)) outside++;
            }
            if (geo.Polygons != null)
            {
                foreach (var poly in geo.Polygons)
                {
                    var t = poly as BoundPolygonTriangle;
                    if (t == null) { nonTri++; continue; }
                    var a = t.Vertex1; var c = t.Vertex2; var e = t.Vertex3;
                    float area = 0.5f * Vector3.Cross(c - a, e - a).Length();
                    if (t.vertIndex1 == t.vertIndex2 || t.vertIndex2 == t.vertIndex3 || t.vertIndex1 == t.vertIndex3 || !(area > DegenerateArea)) degen++;
                    var mt = poly.Material.Type.Index.ToString();
                    int cnt; matCount.TryGetValue(mt, out cnt); matCount[mt] = cnt + 1;
                }
            }
            int bvhNodes = 0, bvhTrees = 0, covered = 0;
            var bvhb = k as BoundBVH;
            if (bvhb != null && bvhb.BVH != null)
            {
                var nodes = bvhb.BVH.Nodes != null ? bvhb.BVH.Nodes.data_items : null;
                bvhNodes = nodes != null ? nodes.Length : 0;
                bvhTrees = (bvhb.BVH.Trees != null && bvhb.BVH.Trees.data_items != null) ? bvhb.BVH.Trees.data_items.Length : 0;
                var seen = new bool[np];
                if (nodes != null)
                    foreach (var n in nodes)
                        if (n.ItemCount > 0)
                            for (int i = n.ItemId; i < n.ItemId + n.ItemCount && i < np; i++) if (i >= 0) seen[i] = true;
                covered = seen.Count(s => s);
                if (!Finite(new Vector3(bvhb.BVH.BoundingBoxMin.X, bvhb.BVH.BoundingBoxMin.Y, bvhb.BVH.BoundingBoxMin.Z))) errors.Add("BVH bbox not finite");
            }
            else errors.Add("child without a BVH");
            if (np > 0 && covered != np) errors.Add("BVH covers " + covered + " of " + np + " polygons");
            if (bvhNodes == 0 || bvhTrees == 0) errors.Add("empty BVH");
            if (degen > 0) errors.Add(degen + " degenerate collision triangles");
            if (nonTri > 0) errors.Add(nonTri + " non-triangle polygons");
            if (nanV > 0) errors.Add(nanV + " NaN/Inf collision vertices");
            if (outside > 0) errors.Add(outside + " collision vertices outside the child bbox");
            if (!Finite(mn) || !Finite(mx)) errors.Add("child bbox not finite");
            ch["polygons"] = np; ch["vertices"] = nv; ch["degenerate"] = degen; ch["bvh_nodes"] = bvhNodes;
            ch["bvh_trees"] = bvhTrees; ch["bvh_covered_polys"] = covered; ch["bbMin"] = V(mn); ch["bbMax"] = V(mx);
            ch["materials"] = geo.Materials != null ? geo.Materials.Length : 0;
            children.Add(ch);
            totPolys += np; totVerts += nv; totDegen += degen;
            if (!Inside(mn, b.BoxMin, b.BoxMax, BoundsSlack) || !Inside(mx, b.BoxMin, b.BoxMax, BoundsSlack))
                errors.Add("child bbox outside the root bbox");
        }
        res["children"] = children;
        res["polygons"] = totPolys;
        res["vertices"] = totVerts;
        res["degenerate_triangles"] = totDegen;
        res["material_type_counts"] = matCount;
    }

    // ------------------------------------------------------------------------------------------ ymap
    static void CheckYmap(YmapFile y, Dictionary<uint, Archetype> archetypes, Dictionary<string, object> res, List<string> errors)
    {
        var md = y.CMapData;
        res["entitiesExtentsMin"] = V(md.entitiesExtentsMin);
        res["entitiesExtentsMax"] = V(md.entitiesExtentsMax);
        res["streamingExtentsMin"] = V(md.streamingExtentsMin);
        res["streamingExtentsMax"] = V(md.streamingExtentsMax);
        var ents = new List<object>();
        if (y.AllEntities == null || y.AllEntities.Length == 0) { errors.Add("no entities"); return; }
        foreach (var e in y.AllEntities)
        {
            var ce = e.CEntityDef;
            var ent = new Dictionary<string, object>();
            ent["archetype"] = ce.archetypeName.ToString();
            ent["position"] = V(ce.position);
            ent["lodDist"] = ce.lodDist;
            Archetype a;
            if (!archetypes.TryGetValue(ce.archetypeName.Hash, out a)) { errors.Add("entity archetype not in the ytyp: " + ce.archetypeName); ents.Add(ent); continue; }
            var q = new Quaternion(ce.rotation.X, ce.rotation.Y, ce.rotation.Z, ce.rotation.W);
            // world AABB of the rotated archetype box
            var mn = new Vector3(float.MaxValue); var mx = new Vector3(float.MinValue);
            for (int i = 0; i < 8; i++)
            {
                var c = new Vector3((i & 1) == 0 ? a.BBMin.X : a.BBMax.X, (i & 2) == 0 ? a.BBMin.Y : a.BBMax.Y, (i & 4) == 0 ? a.BBMin.Z : a.BBMax.Z);
                var w = Vector3.Transform(c, Quaternion.Invert(q)) + ce.position;
                mn = Vector3.Min(mn, w); mx = Vector3.Max(mx, w);
            }
            ent["aabbMin"] = V(mn); ent["aabbMax"] = V(mx);
            bool inEnt = Inside(mn, md.entitiesExtentsMin, md.entitiesExtentsMax, BoundsSlack) && Inside(mx, md.entitiesExtentsMin, md.entitiesExtentsMax, BoundsSlack);
            bool inStr = Inside(mn, md.streamingExtentsMin, md.streamingExtentsMax, BoundsSlack) && Inside(mx, md.streamingExtentsMin, md.streamingExtentsMax, BoundsSlack);
            ent["inside_entities_extents"] = inEnt;
            ent["inside_streaming_extents"] = inStr;
            if (!inEnt) errors.Add("entity " + ce.archetypeName + " outside entitiesExtents");
            if (!inStr) errors.Add("entity " + ce.archetypeName + " outside streamingExtents");
            ents.Add(ent);
        }
        res["entity_list"] = ents;
    }
}
