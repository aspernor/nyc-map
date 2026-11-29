"""Level swap: our gta5.meta reads a trimmed archive list from the resource, without Los Santos's map
archives (whatever tag order their entries use) but with the shared xref archives, and nothing else
changes."""
from targets.fivem_gtav import level_swap as ls

GTA5 = """<CDataFileMgr__ContentsOfDataFileXml>
  <includedXmlFiles>
    <Item>
      <xi:include href="commoncrc:/data/levels/gta5/images.meta" xpointer="xpointer(/dataFiles)"/>
    </Item>
  </includedXmlFiles>
  <dataFiles>
    <Item>
      <filename>platform:/levels/gta5/_citye/downtown_01/downtown_01_metadata_permanent.ityp</filename>
      <fileType>PERMANENT_ITYP_FILE</fileType>
    </Item>
    <Item>
      <filename>platform:/levels/gta5/_citye/citye_xr.ityp</filename>
      <fileType>PERMANENT_ITYP_FILE</fileType>
    </Item>
    <Item>
      <filename>common:/data/levels/gta5/water.xml</filename>
      <fileType>WATER_FILE</fileType>
    </Item>
  </dataFiles>
</CDataFileMgr__ContentsOfDataFileXml>
"""

IMAGES = """<dataFiles>
	<Item>
		<filename>platform:/levels/gta5/_citye/downtown_01/dt1_01.rpf</filename>
		<fileType>RPF_FILE</fileType>
	</Item>
	<Item>
		<contents>CONTENTS_MAP</contents>
		<filename>platform:/levels/gta5/_hills/country_01/cs1_15.rpf</filename>
		<fileType>RPF_FILE</fileType>
	</Item>
	<Item>
		<filename>platform:/levels/gta5/_citye/citye_xr.rpf</filename>
		<fileType>RPF_FILE</fileType>
	</Item>
	<Item>
		<filename>platform:/levels/gta5/props/prop_x.rpf</filename>
		<fileType>RPF_FILE</fileType>
	</Item>
</dataFiles>
"""


def test_level_files_drop_los_santos_map_archives_and_read_the_list_from_the_resource():
    # (archives that DLC change-sets invalidate are kept: see test_change_set_archives_stay_mounted)
    gta5, images, removed = ls.build_level_files(GTA5, IMAGES, resource="city_level")
    assert sorted(removed) == sorted([
        "platform:/levels/gta5/_citye/downtown_01/dt1_01.rpf",
        "platform:/levels/gta5/_hills/country_01/cs1_15.rpf",
        "platform:/levels/gta5/_citye/downtown_01/downtown_01_metadata_permanent.ityp",
    ])
    assert "dt1_01.rpf" not in images and "cs1_15.rpf" not in images
    assert "citye_xr.rpf" in images and "props/prop_x.rpf" in images          # shared assets / props stay
    assert images.count("<Item>") == images.count("</Item>") == 2
    assert 'href="resources:/city_level/data/images.meta"' in gta5
    assert "commoncrc:/data/levels/gta5/images.meta" not in gta5
    assert "metadata_permanent.ityp" not in gta5 and "citye_xr.ityp" in gta5 and "water.xml" in gta5


def test_empty_model_definition_file_keeps_its_name():
    import fivefury as ff

    ytyp = ff.read_ytyp(ls.blank_ytyp_bytes("dt1_01"))
    assert ff.hash_matches(ytyp.name, "dt1_01") and not ytyp.archetypes


def test_change_set_archives_stay_mounted():
    """DLC change-sets switch off some Los Santos archives at session start; unmounting those crashed the
    game (GTA5_Enhanced.exe+0xc6faca), so the swap keeps them."""
    keep = {"platform:/levels/gta5/_citye/downtown_01/dt1_01.rpf"}
    _, images, removed = ls.build_level_files(GTA5, IMAGES, resource="city_level", keep=keep)
    assert "dt1_01.rpf" in images
    assert "platform:/levels/gta5/_citye/downtown_01/dt1_01.rpf" not in removed
    assert "cs1_15.rpf" not in images
