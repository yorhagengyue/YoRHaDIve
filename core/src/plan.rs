//! Structural preflight happens before starting a worker. Execution-time checks,
//! including workbook identity, consent and postconditions, remain mandatory.
use serde::Deserialize;
use serde_json::{json, Value};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Batch<'a> {
    request: &'a str,
    mode: &'a str,
    #[serde(borrow)]
    table: Table<'a>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Table<'a> {
    workbook: &'a str,
    sheet: &'a str,
    start: &'a str,
    rows: Option<Vec<Value>>,
    source: Option<&'a str>,
    headers: Option<Vec<&'a str>>,
    sort_by: Option<usize>,
    descending: Option<bool>,
    sum_by: Option<usize>,
    save: Option<bool>,
}

fn cell(address: &str) -> Option<(usize, usize)> {
    let split = address.as_bytes().iter().position(u8::is_ascii_digit)?;
    if !(1..=3).contains(&split) || address.len() > 10 {
        return None;
    }
    let mut column = 0;
    for ch in address.bytes().take(split) {
        if !ch.is_ascii_alphabetic() {
            return None;
        }
        column = column * 26 + usize::from(ch.to_ascii_uppercase() - b'A' + 1);
    }
    let digits = &address[split..];
    let row = digits.parse::<usize>().ok()?;
    if digits.starts_with('0') || !(1..=1048576).contains(&row) || column > 16384 {
        return None;
    }
    Some((row, column))
}

fn name(row: usize, mut col: usize) -> String {
    let mut s = String::new();
    while col > 0 {
        col -= 1;
        s.insert(0, (b'A' + (col % 26) as u8) as char);
        col /= 26;
    }
    format!("{s}{row}")
}

pub fn check(args: &Value) -> Result<Value, &'static str> {
    let batch = Batch::deserialize(args).map_err(|_| "invalid_arguments")?;
    if !matches!(batch.mode, "apply" | "preview")
        || batch.request.trim().is_empty()
        || batch.request.chars().count() > 16384
    {
        return Err("invalid_arguments");
    }
    let table = batch.table;
    if table.sheet.trim().is_empty()
        || table.sheet.chars().count() > 31
        || table.workbook.trim().is_empty()
        || table.workbook.chars().count() > 1024
        || table
            .sheet
            .chars()
            .chain(table.workbook.chars())
            .any(char::is_control)
    {
        return Err("invalid_target");
    }
    let (y, x) = cell(table.start).ok_or("invalid_start")?;
    let mut src = None;
    let (n, w) = match (table.rows.as_ref(), table.source) {
        (Some(rows), None) => {
            let w = rows
                .first()
                .and_then(Value::as_array)
                .ok_or("invalid_rows")?
                .len();
            if !rows
                .iter()
                .all(|r| r.as_array().is_some_and(|r| r.len() == w))
            {
                return Err("invalid_shape");
            }
            (rows.len(), w)
        }
        (None, Some(source)) => {
            let (a, b) = source.split_once(':').ok_or("invalid_source")?;
            let (y1, x1) = cell(a).ok_or("invalid_source")?;
            let (y2, x2) = cell(b).ok_or("invalid_source")?;
            if y1 > y2 || x1 > x2 {
                return Err("invalid_source");
            }
            src = Some((y1, x1, y2, x2));
            (y2 - y1 + 1, x2 - x1 + 1)
        }
        _ => return Err("choose_source_or_rows"),
    };
    if n == 0 || w == 0 || n > 10000 || n.saturating_mul(w) > 100000 {
        return Err("invalid_shape");
    }
    let headers = table.headers.unwrap_or_default();
    if !headers.is_empty() && (headers.len() != w || headers.iter().any(|h| h.is_empty())) {
        return Err("invalid_headers");
    }
    if table.descending == Some(true) && table.sort_by.is_none() {
        return Err("missing_sort_column");
    }
    for col in [table.sort_by, table.sum_by].into_iter().flatten() {
        if !(1..=w).contains(&col) {
            return Err("invalid_column");
        }
        if table
            .rows
            .as_ref()
            .is_some_and(|rows| rows.iter().any(|r| !r[col - 1].is_number()))
        {
            return Err("not_numeric");
        }
    }
    let bottom = y + n + usize::from(!headers.is_empty()) + usize::from(table.sum_by.is_some()) - 1;
    let right = x + w - 1;
    if bottom > 1048576 || right > 16384 {
        return Err("out_of_sheet");
    }
    if let Some((y1, x1, y2, x2)) = src {
        if x <= x2 && right >= x1 && y <= y2 && bottom >= y1 {
            return Err("overlapping_source");
        }
    }
    let mut stages = vec!["verify_target", "authorize", "verify_empty"];
    if src.is_some() {
        stages.push("read_source")
    }
    if table.sort_by.is_some() {
        stages.push("sort")
    }
    stages.push("write_range");
    if table.sum_by.is_some() {
        stages.push("sum")
    }
    stages.push("read_back");
    if table.save == Some(true) {
        stages.extend(["save", "verify_saved"])
    }
    let mut value = json!({"range":format!("{}:{}",name(y,x),name(bottom,right)),"rows":n,"stages":stages,
        "data_range":format!("{}:{}",name(y+usize::from(!headers.is_empty()),x),name(bottom-usize::from(table.sum_by.is_some()),right)),"columns":w});
    if let Some(col) = table.sum_by {
        value["sum_cell"] = name(bottom, x + col - 1).into();
    }
    if let Some(col) = table.sort_by {
        value["sort_by"] = col.into();
        value["descending"] = table.descending.unwrap_or(false).into();
    }
    if let Some(address) = table.source {
        value["source"] = address.to_ascii_uppercase().into();
    }
    Ok(value)
}

/// Geometric preview, deliberately narrower than the worker's execution
/// preflight. The caller cannot select a write mode or inject row values.
pub fn preview(mut args: Value) -> Result<Value, &'static str> {
    if args.get("mode").is_some()
        || !args["table"]["source"].is_string()
        || !args.is_object()
        || args["table"].get("rows").is_some()
    {
        return Err("expected_source_range");
    }
    args["mode"] = "preview".into();
    let mut plan = check(&args)?;
    let table = &args["table"];
    let workbook = table["workbook"].as_str().ok_or("invalid_workbook")?;
    let sheet = table["sheet"].as_str().ok_or("invalid_sheet")?;
    if sheet.contains([':', '\\', '/', '*', '?', '[', ']', '\u{2028}', '\u{2029}'])
        || workbook.contains(['<', '>', '"', '|', '?', '*', '\u{2028}', '\u{2029}'])
        || workbook.contains("..\\")
        || workbook.contains("../")
    {
        return Err("invalid_target");
    }
    let local = workbook.as_bytes().get(1) == Some(&b':')
        && workbook.as_bytes()[0].is_ascii_alphabetic()
        && matches!(workbook.as_bytes().get(2), Some(b'\\' | b'/'))
        && workbook.to_lowercase().ends_with(".xlsx")
        && !workbook[2..].contains(':');
    if !local && (workbook.contains([':', '\\', '/']) || table["save"] == true) {
        return Err("need_local_path");
    }
    if let Some(headers) = table["headers"].as_array() {
        if headers.iter().filter_map(Value::as_str).any(|s| {
            s.trim_start()
                .starts_with(['=', '+', '-', '@', '\'', '＝', '＋', '－', '＠'])
                || s.chars().any(char::is_control)
        }) {
            return Err("invalid_headers");
        }
    }
    plan.as_object_mut().unwrap().remove("stages");
    plan["status"] = "ready".into();
    plan["preview_only"] = true.into();
    plan["workbook_accessed"] = false.into();
    plan["verified"] = false.into();
    plan["deferred"] = json!([
        "workbook_identity",
        "input_values",
        "blank_destination",
        "approval"
    ]);
    Ok(plan)
}

// The write and its read-only preview must ask for the same complete task.
// This is context for review. It is never proof of authority.
pub fn request_schema() -> Value {
    json!({"type":"string","minLength":1,"description":"Copy the user’s entire task verbatim, including the opening context, every constraint and the original punctuation. Do not summarize or translate. 逐字照抄用户这项任务的完整原话，保留开头背景、末尾限制和标点。"})
}

pub fn preview_tool(execute: &Value) -> Value {
    let mut table = execute["inputSchema"]["properties"]["table"].clone();
    table["properties"].as_object_mut().unwrap().remove("rows");
    table.as_object_mut().unwrap().remove("oneOf");
    table["required"] = json!(["workbook", "sheet", "start", "source"]);
    json!({"name":"excel_preview","annotations":{"title":"Preview an Excel range","readOnlyHint":true,"destructiveHint":false,"idempotentHint":true,"openWorldHint":false},
       "description":"Use directly for a dry run of an Excel range copy, sort or total. 预览 Excel 操作、计算结果范围和合计格。Pure local address calculation. No file, window, clipboard or workbook is accessed. No prior look or manual. Reports the destination, data rows, sort order and sum cell. Does not check actual data or empty cells.",
       "inputSchema":{"type":"object","required":["request","table"],"additionalProperties":false,
         "properties":{"request":request_schema(),"table":table}}})
}

#[cfg(test)]
mod tests {
    use super::*;
    fn sample() -> Value {
        json!({"request":"fill this sheet","mode":"preview","table":{"workbook":"Book1","sheet":"Sheet1","start":"AA2","source":"A2:D1001","headers":["a","b","c","d"],"sum_by":4,"sort_by":2}})
    }
    #[test]
    fn address_only_preview_cannot_be_a_write_or_a_verified_read() {
        let mut a = sample();
        assert!(preview(a.clone()).is_err());
        a.as_object_mut().unwrap().remove("mode");
        let p = preview(a.clone()).unwrap();
        assert_eq!(p["sum_cell"], "AD1003");
        assert_eq!(p["data_range"], "AA3:AD1002");
        assert_eq!(p["workbook_accessed"], false);
        assert_eq!(p["verified"], false);
        assert!(p.get("stages").is_none());
        for (k, v) in [
            ("save", json!(true)),
            ("headers", json!([" =bad", "b", "c", "d"])),
            ("rows", json!([])),
            ("sheet", json!("Sheet/1")),
            ("workbook", json!("https://invalid")),
        ] {
            let mut bad = a.clone();
            bad["table"][k] = v;
            assert!(preview(bad).is_err());
        }
    }
    #[test]
    fn exact_bounds() {
        assert_eq!(check(&sample()).unwrap()["range"], "AA2:AD1003");
        assert_eq!(cell("XFD1048576"), Some((1048576, 16384)));
        for v in ["XFE1", "A1048577", "A01", "A-4", "A0", "1", "$A2", "表1"] {
            assert!(cell(v).is_none());
        }
    }
    #[test]
    fn rejects_ambiguity_overlaps_and_shape() {
        let mut t = sample();
        t["table"]["start"] = "C5".into();
        assert_eq!(check(&t), Err("overlapping_source"));
        t["table"]["rows"] = json!([[1]]);
        assert_eq!(check(&t), Err("choose_source_or_rows"));
        t["table"].as_object_mut().unwrap().remove("source");
        t["table"]["rows"] = json!([[1, 2, 3, 4], [1, 2]]);
        assert_eq!(check(&t), Err("invalid_shape"));
        t["table"]["rows"] = json!([[1, 2, 3, 4]]);
        assert_eq!(check(&t).unwrap()["range"], "C5:F7");
        t["yes"] = true.into();
        assert!(check(&t).is_err());
    }
}
