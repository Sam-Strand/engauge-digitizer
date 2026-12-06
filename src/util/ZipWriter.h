/******************************************************************************************************
 * (C) 2026 engauge-digitizer contributors. This file is part of Engauge Digitizer, which is released *
 * under GNU General Public License version 2 (GPLv2) or (at your option) any later version. See file *
 * LICENSE or go to gnu.org/licenses for details. Distribution requires prior written permission.     *
 ******************************************************************************************************/

#ifndef ZIP_WRITER_H
#define ZIP_WRITER_H

#include <QByteArray>
#include <QList>
#include <QString>

class QIODevice;

/// Minimal ZIP archive writer. Files are stored without compression (STORE method),
/// which is sufficient for XLSX output and avoids any external dependencies.
class ZipWriter
{
 public:
  /// Single constructor. The device must be open for writing.
  ZipWriter (QIODevice &device);

  /// Add one file to the archive.
  bool addFile (const QString &pathInZip,
                const QByteArray &data);

  /// Write the central directory and close the archive.
  bool finish ();

 private:
  struct Entry
  {
    QString name;
    QByteArray data;
    quint32 crc;
    quint32 offset;
  };

  QIODevice &m_device;
  QList<Entry> m_entries;
  bool m_finished;
};

#endif // ZIP_WRITER_H
