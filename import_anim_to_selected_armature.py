import bpy, pkg_animations
import importlib; importlib.reload(pkg_animations)

arm = bpy.context.active_object
pkg_animations.apply_hkx_action_to_armature(arm, r"d:\Download\Golden_Axe_BR\model\hkx_extracted\DVD_Act1_Level1\Animations\HavokAnim_tyr_gnd_add_head_down.hkx")
