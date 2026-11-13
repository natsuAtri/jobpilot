"""Shared field semantics. Normalize only explicit, unambiguous legacy values."""
import json
from pathlib import Path

from .models import ResumeDoc

SCHEMA = json.loads((Path(__file__).resolve().parent.parent / "static/field-schema.json").read_text("utf-8"))
SEMANTICS = """
字段规范（解析与补充一致）：
education: org=学校，role=学历，meta 包含专业、学位、就读状态。学历与学位分别记录：本科不代表已经取得学士；硕士学位不代表已毕业。仅有“硕士”时保留原文，不猜测。
award: org=颁发机构，role=获奖等次（如一等奖），meta[奖项名称]=竞赛或荣誉名称，meta[荣誉级别]=院级/校级/市级/省级/国家级/国际级。学校名不能当奖项名称，也不能仅凭颁发机构推断荣誉级别。荣誉称号、团队称号属于奖项名称，不是获奖等次；没有明确等次时 role 留空。通用选项不能根据单份简历中的个别表述扩充。
cert: org=证书名称，role=颁发机构，meta[有效期]仅记录明确时间。
experience: org=公司，role=职位；project: org=项目名称，role=担任角色，meta[技术栈]；skill: org=技能分类。
章节归属根据标题、相邻内容及经历语义综合判断，不能看到大学名称就认定教育，也不能把教育经历放进荣誉。无法判断时保留 other 和原文，供复核。
时间保留原文精度，只有年份不得补月份。所在地与籍贯不能互推。缺失字段留空，不补写事实。未知的元数据保留。
add_item 可同时提供 location 和 meta 对象；set_meta 使用上述标准名称。
"""

def normalize_doc(doc: ResumeDoc) -> ResumeDoc:
    for section in doc.sections:
        for item in section.items:
            if section.type in ("project", "experience"):
                role_keys = ("角色", "担任角色") if section.type == "project" else ("职位", "职务")
                for key in role_keys:
                    value = item.meta.get(key)
                    if value and (not item.role or item.role == value):
                        item.role = value
                        del item.meta[key]
            aliases = {"竞赛": "奖项名称", "项目": "奖项名称", "奖项": "奖项名称", "奖项等级": "荣誉级别"} if section.type == "award" else {}
            for old, new in aliases.items():
                if old in item.meta and new not in item.meta:
                    # A legacy level label may actually contain a prize: don't misclassify it.
                    if old == "奖项等级" and item.meta[old] not in SCHEMA["options"]["level"]:
                        continue
                    item.meta[new] = item.meta.pop(old)
            if section.type == "education" and item.role in ("学士", "文学学士", "工学学士", "理学学士"):
                if not item.meta.get("学位"):
                    item.meta["学位"] = item.role
                    item.role = None
            if section.type == "award" and item.role is not None and item.role in SCHEMA["options"]["level"]:
                if not item.meta.get("荣誉级别"):
                    item.meta["荣誉级别"] = item.role
                    item.role = None
    return doc


def field_issues(section_type, item):
    """Return review questions; never reclassify a record on institution name alone."""
    questions = []
    role_keys = {"project": ("角色", "担任角色"), "experience": ("职位", "职务")}.get(section_type, ())
    for key in role_keys:
        if item.role and item.meta.get(key) and item.role != item.meta[key]:
            questions.append(f"「{item.org or '经历'}」的角色记录不一致：「{item.role}」与「{item.meta[key]}」，请确认。")
    if section_type == "award" and item.org and not item.meta.get("奖项名称") and not item.bullets:
        questions.append(f"「{item.org}」目前只记录了机构和等次，请确认具体奖项名称及章节归属。")
    if section_type == "education" and item.role and item.role not in SCHEMA["options"]["education"]:
        questions.append(f"「{item.org or '教育经历'}」的「{item.role}」是学历还是学位？原文已保留，请确认。")
    return questions


def normalize_personal(values):
    values = dict(values)
    if values.get("edu_degree") in ("学士", "文学学士", "工学学士", "理学学士") and not values.get("edu_academic_degree"):
        values["edu_academic_degree"] = values["edu_degree"]
        values["edu_degree"] = ""
    return values
