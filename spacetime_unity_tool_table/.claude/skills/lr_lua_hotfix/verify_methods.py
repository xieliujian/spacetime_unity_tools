#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
XLua 热修复方法和字段验证脚本（增强版）
用于验证 C# 方法是否存在于指定版本的代码中，并分析字段变更

用法：
    python verify_methods.py <old_revision> <new_revision> <file_path> <method_names>

示例：
    python verify_methods.py 157967 157968 \
        "Assets/Script/UISript/EquipStrengthenPanel/EquipStrengthenUIFlow.cs" \
        ".ctor,ShowStrengthenObj,OnDestroy"
"""

import subprocess
import sys
import re


def get_file_content(svn_url, revision, file_path):
    """获取指定版本的文件内容"""
    full_url = f"{svn_url}/{file_path}"

    try:
        result = subprocess.run(
            ["svn", "cat", "-r", str(revision), full_url],
            capture_output=True,
            text=True,
            encoding='utf-8',
            timeout=30
        )

        if result.returncode != 0:
            return None

        return result.stdout
    except:
        return None


def get_svn_diff(svn_url, old_rev, new_rev, file_path):
    """获取 SVN diff"""
    full_url = f"{svn_url}/{file_path}"

    try:
        result = subprocess.run(
            ["svn", "diff", "-r", f"{old_rev}:{new_rev}", full_url],
            capture_output=True,
            text=True,
            encoding='utf-8',
            timeout=30
        )

        if result.returncode != 0:
            return None

        return result.stdout
    except:
        return None


def verify_method_exists(content, method_name):
    """验证方法是否存在于文件内容中"""
    if not content:
        return (False, -1, "No content")

    lines = content.split('\n')

    # 构造函数特殊处理
    if method_name == '.ctor':
        class_match = re.search(r'class\s+(\w+)', content)
        if class_match:
            method_name = class_match.group(1)

    patterns = [
        rf'^\s*(public|private|protected|override|static|internal)\s+.*\s+{re.escape(method_name)}\s*\(',
        rf'^\s*(public|private|protected|override|static|internal)\s+{re.escape(method_name)}\s*\(',
        rf'^\s*\w+\s+{re.escape(method_name)}\s*\(',
    ]

    for i, line in enumerate(lines, 1):
        for pattern in patterns:
            if re.search(pattern, line):
                signature = line.strip()
                j = i
                while ')' not in signature and j < len(lines):
                    signature += ' ' + lines[j].strip()
                    j += 1
                return (True, i, signature)

    return (False, -1, "Method not found")


def extract_fields_from_diff(diff_content):
    """从 diff 中提取字段变更"""
    new_fields = []
    deleted_fields = []
    modified_methods = set()

    for line in diff_content.split('\n'):
        # 新增的字段
        if line.startswith('+') and not line.startswith('+++'):
            # 匹配字段定义：[SerializeField] Type fieldName; 或 Type fieldName = value;
            field_match = re.search(
                r'^\+\s+(?:\[[\w\s]+\])?\s*(public|private|protected|internal)?\s*(\w+(?:<[\w,\s]+>)?)\s+(\w+)\s*[;=]',
                line
            )
            if field_match:
                field_type = field_match.group(2)
                field_name = field_match.group(3)
                # 过滤掉明显不是字段的（如方法调用）
                if not re.search(r'\(|\)|{|}', line):
                    new_fields.append({
                        'name': field_name,
                        'type': field_type,
                        'definition': line.strip()[1:].strip()
                    })

        # 删除的字段
        if line.startswith('-') and not line.startswith('---'):
            field_match = re.search(
                r'^\-\s+(?:\[[\w\s]+\])?\s*(public|private|protected|internal)?\s*(\w+(?:<[\w,\s]+>)?)\s+(\w+)\s*[;=]',
                line
            )
            if field_match:
                field_type = field_match.group(2)
                field_name = field_match.group(3)
                if not re.search(r'\(|\)|{|}', line):
                    deleted_fields.append({
                        'name': field_name,
                        'type': field_type,
                        'definition': line.strip()[1:].strip()
                    })

        # 修改的方法（在 diff 中出现的方法）
        if line.startswith('+') or line.startswith('-'):
            method_match = re.search(r'(public|private|protected|internal|override|static)?\s*\w+\s+(\w+)\s*\(', line)
            if method_match:
                method_name = method_match.group(2)
                # 过滤掉常见的非方法关键字和 C# 类型名（首字母大写且不是动词开头的通常是类型）
                skip_names = {
                    'if', 'for', 'while', 'switch', 'new', 'return', 'foreach',
                    # C# 常见类型名
                    'GameObject', 'Transform', 'Vector3', 'Vector2', 'Quaternion',
                    'List', 'Dictionary', 'HashSet', 'string', 'int', 'float',
                    'bool', 'void', 'var', 'object', 'String', 'Int32', 'Single',
                    # Unity 类型
                    'Coroutine', 'MonoBehaviour', 'Component', 'Behaviour',
                }
                if method_name not in skip_names:
                    modified_methods.add(method_name)

    return new_fields, deleted_fields, list(modified_methods)


def main():
    # 设置 UTF-8 输出（Windows 兼容）
    if sys.platform == 'win32':
        import io
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8')

    if len(sys.argv) < 5:
        print("用法: python verify_methods.py <old_revision> <new_revision> <file_path> <method_names>")
        print("示例: python verify_methods.py 157967 157968 'Assets/Script/xxx.cs' 'OnCreate,OnClose'")
        sys.exit(1)

    svn_url = "svn://svnse.lingrendev.com/proj_se/trunk/develop/client/project"
    old_rev = sys.argv[1]
    new_rev = sys.argv[2]
    file_path = sys.argv[3]
    method_names = sys.argv[4].split(',')

    print(f"验证版本 {old_rev} 的文件 {file_path}")
    print("=" * 80)

    # 获取旧版本文件内容
    old_content = get_file_content(svn_url, old_rev, file_path)
    if not old_content:
        print(f"❌ 无法获取旧版本 {old_rev} 的文件内容")
        sys.exit(1)

    # 获取新版本文件内容
    new_content = get_file_content(svn_url, new_rev, file_path)

    # 获取 diff
    diff_content = get_svn_diff(svn_url, old_rev, new_rev, file_path)

    # 验证方法
    print("\n📋 方法验证：\n")
    method_results = []
    for method_name in method_names:
        method_name = method_name.strip()
        exists, line_num, signature = verify_method_exists(old_content, method_name)

        method_results.append({
            'method': method_name,
            'exists': exists,
            'line': line_num,
            'signature': signature
        })

        if exists:
            print(f"[OK] {method_name}: Exists (Line {line_num})")
            print(f"     Signature: {signature}")
        else:
            print(f"[FAIL] {method_name}: Not Found")
            print(f"       Reason: {signature}")
        print()

    # 分析字段变更
    if diff_content:
        new_fields, deleted_fields, modified_methods = extract_fields_from_diff(diff_content)

        if new_fields:
            print("\n🆕 新增字段（旧版本不存在）：\n")
            for field in new_fields:
                print(f"  - {field['name']} ({field['type']})")
                print(f"    定义: {field['definition']}")
            print()

        if deleted_fields:
            print("\n🗑️  删除的字段：\n")
            for field in deleted_fields:
                print(f"  - {field['name']} ({field['type']})")
                print(f"    定义: {field['definition']}")
            print()

        if modified_methods:
            print("\n🔧 可能被修改的方法：\n")
            for method in modified_methods:
                print(f"  - {method}")
            print()

    # 输出表格
    print("\n" + "=" * 80)
    print("Method Verification Table:")
    print("| Method | Exists in Old Version | Line | Strategy |")
    print("|--------|----------------------|------|----------|")
    for r in method_results:
        strategy = "hotfix_ex" if r['exists'] else "local function"
        exists_str = "[OK] Exists" if r['exists'] else "[FAIL] Not Found"
        line_str = str(r['line']) if r['exists'] else "-"
        print(f"| {r['method']} | {exists_str} | {line_str} | {strategy} |")


if __name__ == "__main__":
    main()
