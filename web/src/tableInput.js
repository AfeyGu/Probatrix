// 表格参数的值只包含 JSON 数据。每次应用都生成计算项自己的数组与行对象。
export function cloneTable(value) {
  return value == null ? value : JSON.parse(JSON.stringify(value))
}

export function tableSummary(field, value) {
  if (value === undefined) return field.required ? '待录入' : '未填写'
  return Array.isArray(value) ? `${value.length} 行` : '待修正'
}

export function columnLabel(column) {
  const name = column.label || column.name
  return column.unit ? `${name}（${column.unit}）` : name
}

export function emptyRow(columns) {
  return Object.fromEntries(columns.filter(column => Object.hasOwn(column, 'default'))
    .map(column => [column.name, column.default]))
}

const INTEGER = /^[+-]?\d+$/
const DECIMAL = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i

export function prepareRows(rows, columns) {
  const errors = []
  const value = rows.map((row, index) => {
    const data = { ...row }
    for (const column of columns) {
      const key = column.name
      if (!Object.hasOwn(row, key) && !column.required) continue
      const cell = row[key]
      const text = typeof cell === 'string' ? cell.trim() : cell
      if (text == null || text === '') {
        if (column.nullable) data[key] = null
        else if (!column.required && column.type === 'str' && !column.choices) data[key] = ''
        else if (!column.required) delete data[key]
        else errors.push({ path: [index, key], message: '请填写此项' })
      } else if (column.choices) {
        const choice = column.choices.find(option => Object.is(option, cell))
          ?? column.choices.find(option => String(option) === text)
        if (choice === undefined) errors.push({ path: [index, key], message: '请选择该列允许的值' })
        else data[key] = choice
      } else if (column.type === 'int' || column.type === 'float') {
        const number = Number(text)
        const valid = (column.type === 'int' ? INTEGER : DECIMAL).test(String(text)) && Number.isFinite(number)
        if (!valid || (column.type === 'int' && !Number.isSafeInteger(number))) {
          errors.push({ path: [index, key], message: column.type === 'int' ? '请输入有效整数' : '请输入有限的数值' })
        } else data[key] = number
      } else if (column.type === 'bool') {
        const word = String(text).toLowerCase()
        if (['true', '是', '1'].includes(word)) data[key] = true
        else if (['false', '否', '0'].includes(word)) data[key] = false
        else errors.push({ path: [index, key], message: '请输入是或否' })
      }
    }
    return data
  })
  return { value, errors }
}

export function readClipboardTable(text) {
  const rows = []
  let row = []
  let cell = ''
  let quoted = false
  let quoteEnded = false
  const source = text.replace(/\r\n?/g, '\n')
  for (let index = 0; index < source.length; index++) {
    const char = source[index]
    if (quoted) {
      if (char !== '"') cell += char
      else if (source[index + 1] === '"') { cell += '"'; index++ }
      else { quoted = false; quoteEnded = true }
      continue
    }
    if (char === '\t' || char === '\n') {
      row.push(cell)
      cell = ''
      quoteEnded = false
      if (char === '\n') { rows.push(row); row = [] }
    } else if (quoteEnded) {
      throw new Error('粘贴内容的引号格式有误')
    } else if (char === '"' && cell === '') quoted = true
    else cell += char
  }
  if (quoted) throw new Error('粘贴内容的引号未闭合')
  if (cell !== '' || row.length || !source.endsWith('\n')) rows.push([...row, cell])
  if (!rows.length || rows.some(cells => cells.length !== rows[0].length)) {
    throw new Error('请复制 Excel 中列数一致的矩形区域，保留其中的空单元格')
  }
  return rows
}

const heading = text => text.normalize('NFKC').replace(/\s/g, '').toLowerCase()
const headerMatches = (text, column) => [columnLabel(column), column.unit ? `${column.name}(${column.unit})` : column.name]
  .some(label => heading(label) === heading(text))

export function looksLikeHeader(cells, columns) {
  return cells.some(text => columns.some(column => headerMatches(text, column)
    || [column.name, column.label].some(name => name && heading(text).startsWith(`${heading(name)}(`))))
}

export function planPaste(cells, field, rowCount, row, col, withHeader) {
  const { columns, max_rows: maxRows } = field
  let targets
  if (withHeader) {
    targets = cells[0].map(text => {
      const matches = columns.filter(column => headerMatches(text, column))
      if (matches.length !== 1) throw new Error(`无法匹配表头「${text}」，请核对列名和单位`)
      return matches[0]
    })
    if (new Set(targets).size !== targets.length) throw new Error('粘贴的表头重复')
  } else {
    targets = columns.slice(col, col + cells[0].length)
    if (targets.length !== cells[0].length) throw new Error('从选中格起，粘贴范围超出表格的列数')
  }
  const records = withHeader ? cells.slice(1) : cells
  if (!records.length) throw new Error('请同时复制表头下的数据')
  const append = Math.max(0, row + records.length - rowCount)
  if (append && maxRows != null && rowCount + append > maxRows) throw new Error(`最多可填 ${maxRows} 行`)
  return { records, targets, append }
}
