#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Lua 热修复规则检查脚本

用法：
    python check_lua_rules.py <lua_file> <checklist_file>

示例：
    python check_lua_rules.py \
        "Assets/Script/Lua/hotfixs/uiscript/equip_strengthen_ui_flow.lua" \
        ".claude/skills/lr_lua_hotfix/checklists/CHECKLIST_157974_157968.md"
"""

import sys
import re
import os


def parse_checklist(checklist_file):
    """解析检查清单文件"""
    if not os.path.exists(checklist_file):
        return None

    with open(checklist_file, 'r', encoding='utf-8') as f:
        content = f.read()

    checklist = {
        'methods': [],
        'is_singleton': False,
        'file_type': None,
        'new_fields': []
    }

    # 解析方法验证表
    method_table_match = re.search(r'## 方法验证表.*?\n(.*?)\n##', content, re.DOTALL)
    if method_table_match:
        table_content = method_table_match.group(1)
        for line in table_content.split('\n'):
            if '|' in line and 'Not Found' in line:
                # 提取方法名
                parts = [p.strip() for p in line.split('|')]
                if len(parts) >= 2:
                    method_name = parts[1].strip()
                    if method_name and method_name != '方法名':
                        checklist['methods'].append({
                            'name': method_name,
                            'status': 'Not Found'
                        })

    # 解析文件类型
    if 'Page' in content or 'Panel' in content or 'UIFlow' in content:
        checklist['is_singleton'] = True
        if 'Page' in content:
            checklist['file_type'] = 'Page'
        elif 'Panel' in content:
            checklist['file_type'] = 'Panel'
        elif 'UIFlow' in content:
            checklist['file_type'] = 'UIFlow'

    # 解析新增字段
    field_table_match = re.search(r'## 新增字段处理.*?\n(.*?)\n##', content, re.DOTALL)
    if field_table_match:
        table_content = field_table_match.group(1)
        for line in table_content.split('\n'):
            if '|' in line and '单例' in line:
                parts = [p.strip() for p in line.split('|')]
                if len(parts) >= 4:
                    field_name = parts[1].strip()
                    storage_type = parts[3].strip()
                    if field_name and field_name != '字段名':
                        checklist['new_fields'].append({
                            'name': field_name,
                            'storage': storage_type
                        })

    return checklist


def check_lua_file(lua_file, checklist):
    """检查 Lua 文件是否符合规则"""
    if not os.path.exists(lua_file):
        return [f"❌ Lua 文件不存在: {lua_file}"]

    with open(lua_file, 'r', encoding='utf-8') as f:
        lua_content = f.read()

    errors = []
    warnings = []

    # 检查1：新增方法是否错误使用了 hotfix_ex
    for method in checklist['methods']:
        if method['status'] == 'Not Found':
            # 检查是否用 hotfix_ex 注册了新增方法
            pattern = rf'util\.hotfix_ex\([^,]+,\s*["\']\.?{re.escape(method["name"])}["\']'
            if re.search(pattern, lua_content):
                errors.append(f"❌ 错误1：{method['name']} 是新增方法，不能用 hotfix_ex 注册")
                errors.append(f"   正确做法：定义为 local function")

    # 检查2：单例类是否过度使用 Map
    if checklist['is_singleton']:
        # 查找 Map 定义
        map_pattern = r'local\s+(s_\w+Map)\s*=\s*\{\}'
        maps = re.findall(map_pattern, lua_content)
        if maps:
            warnings.append(f"⚠️  警告1：{checklist['file_type']} 是单例类，发现 Map 定义：{', '.join(maps)}")
            warnings.append(f"   建议：单例类用本地变量代替 Map")

    # 检查3：是否合并了多个类
    hotfix_pattern = r'function\s+Hotfix_(\w+)\s*\('
    hotfix_functions = re.findall(hotfix_pattern, lua_content)
    if len(hotfix_functions) > 1:
        errors.append(f"❌ 错误2：文件包含 {len(hotfix_functions)} 个类：{', '.join(hotfix_functions)}")
        errors.append(f"   正确做法：一个 C# 类 = 一个 Lua 文件")

    # 检查4：VarList 操作符重载
    if 'varList:op_LessThan' in lua_content or 'varList:op_GreaterThan' in lua_content:
        errors.append(f"❌ 错误3：VarList 使用了操作符重载方法")
        errors.append(f"   正确做法：使用 varList:AddInt() / varList:AddString()")

    # 检查5：扩展方法调用方式
    # 检查是否有 kernel:GetString 这样的调用（应该是静态调用）
    if re.search(r'kernel:Get(String|Int|Float)', lua_content):
        warnings.append(f"⚠️  警告2：发现 kernel:GetXxx() 调用")
        warnings.append(f"   建议：扩展方法应使用静态调用 CS.KernelExtend.GetXxx(kernel, ...)")

    # 检查6：构造函数是否调用了 self:ctor()
    if re.search(r'util\.hotfix_ex\([^,]+,\s*[""]\.ctor[""]', lua_content):
        if 'self:ctor(' in lua_content:
            errors.append(f"❌ 错误4：构造函数中调用了 self:ctor()")
            errors.append(f"   正确做法：手动复制构造函数的所有初始化逻辑")

    return errors, warnings


def main():
    # 设置 UTF-8 输出（Windows 兼容）
    if sys.platform == 'win32':
        import io
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8')

    if len(sys.argv) != 3:
        print("用法: python check_lua_rules.py <lua_file> <checklist_file>")
        sys.exit(1)

    lua_file = sys.argv[1]
    checklist_file = sys.argv[2]

    print(f"检查 Lua 文件: {lua_file}")
    print(f"对照检查清单: {checklist_file}")
    print("=" * 80)

    # 解析检查清单
    checklist = parse_checklist(checklist_file)
    if checklist is None:
        print(f"❌ 无法读取检查清单文件: {checklist_file}")
        sys.exit(1)

    # 检查 Lua 文件
    errors, warnings = check_lua_file(lua_file, checklist)

    # 输出结果
    if errors:
        print("\n🚫 发现错误：")
        for error in errors:
            print(error)

    if warnings:
        print("\n⚠️  发现警告：")
        for warning in warnings:
            print(warning)

    if not errors and not warnings:
        print("\n✅ 所有检查通过！")
        sys.exit(0)
    elif errors:
        print("\n" + "=" * 80)
        print(f"❌ 规则检查失败：发现 {len(errors)} 个错误")
        sys.exit(1)
    else:
        print("\n" + "=" * 80)
        print(f"⚠️  规则检查通过，但有 {len(warnings)} 个警告")
        sys.exit(0)


if __name__ == '__main__':
    main()
