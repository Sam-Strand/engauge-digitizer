/******************************************************************************************************
 * (C) 2026 engauge-digitizer contributors. This file is part of Engauge Digitizer, which is released *
 * under GNU General Public License version 2 (GPLv2) or (at your option) any later version. See file *
 * LICENSE or go to gnu.org/licenses for details. Distribution requires prior written permission.     *
 ******************************************************************************************************/

#include "ExportXlsx.h"
#include "ZipWriter.h"
#include <QIODevice>
#include <QXmlStreamWriter>

// Excel cell reference like A1, B1, ..., AA1, AB1, ...
static QString cellReference (int row, int col)
{
  QString letters;
  int c = col;
  while (c >= 0) {
    letters.prepend (QChar ('A' + (c % 26)));
    c = c / 26 - 1;
  }
  return QString ("%1%2").arg (letters).arg (row + 1);
}

ExportXlsx::ExportXlsx ()
{
}

void ExportXlsx::setRows (const QList<QStringList> &rows)
{
  m_rows = rows;
}

bool ExportXlsx::writeToDevice (QIODevice &device) const
{
  ZipWriter zip (device);

  if (!zip.addFile ("[Content_Types].xml", buildContentTypesXml ().toUtf8 ())) {
    return false;
  }
  if (!zip.addFile ("_rels/.rels", buildRootRelsXml ().toUtf8 ())) {
    return false;
  }
  if (!zip.addFile ("xl/workbook.xml", buildWorkbookXml ().toUtf8 ())) {
    return false;
  }
  if (!zip.addFile ("xl/_rels/workbook.xml.rels", buildWorkbookRelsXml ().toUtf8 ())) {
    return false;
  }
  if (!zip.addFile ("xl/worksheets/sheet1.xml", buildSheetXml ().toUtf8 ())) {
    return false;
  }

  return zip.finish ();
}

QString ExportXlsx::buildSheetXml () const
{
  QString xml;
  QXmlStreamWriter writer (&xml);
  writer.setAutoFormatting (false);
  writer.writeStartDocument ("1.0", true);
  writer.writeStartElement ("worksheet");
  writer.writeDefaultNamespace ("http://schemas.openxmlformats.org/spreadsheetml/2006/main");
  writer.writeStartElement ("sheetData");

  for (int row = 0; row < m_rows.size (); row++) {
    const QStringList &cells = m_rows.at (row);
    writer.writeStartElement ("row");
    writer.writeAttribute ("r", QString::number (row + 1));

    for (int col = 0; col < cells.size (); col++) {
      QString cell = cells.at (col);

      // Числа могут прийти с запятой как десятичным разделителем (локаль ru_RU).
      // XLSX всегда хранит числа с точкой, поэтому нормализуем запятую в точку.
      QString normalized = cell;
      normalized.replace (",", ".");

      bool isNumber = false;
      normalized.toDouble (&isNumber);

      writer.writeStartElement ("c");
      writer.writeAttribute ("r", cellReference (row, col));

      if (!cell.isEmpty () && isNumber) {
        writer.writeTextElement ("v", normalized);
      } else {
        writer.writeAttribute ("t", "inlineStr");
        writer.writeStartElement ("is");
        writer.writeTextElement ("t", cell);
        writer.writeEndElement (); // is
      }

      writer.writeEndElement (); // c
    }

    writer.writeEndElement (); // row
  }

  writer.writeEndElement (); // sheetData
  writer.writeEndElement (); // worksheet
  writer.writeEndDocument ();
  return xml;
}

QString ExportXlsx::buildWorkbookXml () const
{
  return QString (
    "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
    "<workbook xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\" "
    "xmlns:r=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships\">"
    "<sheets><sheet name=\"Sheet1\" sheetId=\"1\" r:id=\"rId1\"/></sheets>"
    "</workbook>");
}

QString ExportXlsx::buildContentTypesXml () const
{
  return QString (
    "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
    "<Types xmlns=\"http://schemas.openxmlformats.org/package/2006/content-types\">"
    "<Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/>"
    "<Default Extension=\"xml\" ContentType=\"application/xml\"/>"
    "<Override PartName=\"/xl/workbook.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml\"/>"
    "<Override PartName=\"/xl/worksheets/sheet1.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml\"/>"
    "</Types>");
}

QString ExportXlsx::buildRootRelsXml () const
{
  return QString (
    "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
    "<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">"
    "<Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument\" Target=\"xl/workbook.xml\"/>"
    "</Relationships>");
}

QString ExportXlsx::buildWorkbookRelsXml () const
{
  return QString (
    "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
    "<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">"
    "<Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet\" Target=\"worksheets/sheet1.xml\"/>"
    "</Relationships>");
}
