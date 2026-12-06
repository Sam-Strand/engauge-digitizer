/******************************************************************************************************
 * (C) 2026 engauge-digitizer contributors. This file is part of Engauge Digitizer, which is released *
 * under GNU General Public License version 2 (GPLv2) or (at your option) any later version. See file *
 * LICENSE or go to gnu.org/licenses for details. Distribution requires prior written permission.     *
 ******************************************************************************************************/

#ifndef EXPORT_XLSX_H
#define EXPORT_XLSX_H

#include <QList>
#include <QString>
#include <QStringList>

class QIODevice;

/// Writer for XLSX files. Only writing is supported. The file is assembled
/// directly as a ZIP archive of XML parts, without any external dependency.
class ExportXlsx
{
 public:
  /// Single constructor.
  ExportXlsx ();

  /// Set table rows. Each row is a list of cells. Cells that parse as numbers
  /// are written as numeric cells, everything else as text.
  void setRows (const QList<QStringList> &rows);

  /// Write the XLSX file to the device. Returns true on success.
  bool writeToDevice (QIODevice &device) const;

 private:
  QString buildSheetXml () const;
  QString buildWorkbookXml () const;
  QString buildContentTypesXml () const;
  QString buildRootRelsXml () const;
  QString buildWorkbookRelsXml () const;

  QList<QStringList> m_rows;
};

#endif // EXPORT_XLSX_H
