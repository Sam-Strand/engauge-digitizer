/******************************************************************************************************
 * (C) 2026 engauge-digitizer contributors. This file is part of Engauge Digitizer, which is released *
 * under GNU General Public License version 2 (GPLv2) or (at your option) any later version. See file *
 * LICENSE or go to gnu.org/licenses for details. Distribution requires prior written permission.     *
 ******************************************************************************************************/

#include "ZipWriter.h"
#include <QDateTime>
#include <QIODevice>

// Standard CRC-32 (IEEE 802.3, reflected polynomial), identical to zlib/ZIP crc32.
static quint32 zipCrc32 (const QByteArray &data)
{
  quint32 crc = 0xFFFFFFFF;
  for (int i = 0; i < data.size (); i++) {
    crc ^= static_cast<quint8> (data.at (i));
    for (int bit = 0; bit < 8; bit++) {
      if (crc & 1) {
        crc = (crc >> 1) ^ 0xEDB88320u;
      } else {
        crc >>= 1;
      }
    }
  }
  return crc ^ 0xFFFFFFFFu;
}

static void putU16 (QByteArray &out, quint16 value)
{
  out.append (static_cast<char> (value & 0xFF));
  out.append (static_cast<char> ((value >> 8) & 0xFF));
}

static void putU32 (QByteArray &out, quint32 value)
{
  out.append (static_cast<char> (value & 0xFF));
  out.append (static_cast<char> ((value >> 8) & 0xFF));
  out.append (static_cast<char> ((value >> 16) & 0xFF));
  out.append (static_cast<char> ((value >> 24) & 0xFF));
}

static quint16 dosTime ()
{
  QDateTime now = QDateTime::currentDateTime ();
  QDate date = now.date ();
  QTime time = now.time ();
  return static_cast<quint16> (((date.year () - 1980) << 9) |
                               (date.month () << 5) |
                               date.day ());
}

static quint16 dosDate ()
{
  QTime time = QTime::currentTime ();
  return static_cast<quint16> ((time.hour () << 11) |
                               (time.minute () << 5) |
                               (time.second () / 2));
}

ZipWriter::ZipWriter (QIODevice &device) :
  m_device (device),
  m_finished (false)
{
}

bool ZipWriter::addFile (const QString &pathInZip,
                         const QByteArray &data)
{
  if (m_finished) {
    return false;
  }

  Entry entry;
  entry.name = pathInZip;
  entry.data = data;
  entry.crc = zipCrc32 (data);
  entry.offset = static_cast<quint32> (m_device.pos ());

  QByteArray nameBytes = pathInZip.toUtf8 ();

  QByteArray header;
  putU32 (header, 0x04034b50);               // local file header signature
  putU16 (header, 20);                       // version needed to extract
  putU16 (header, 0x0800);                   // general purpose flag: UTF-8 name
  putU16 (header, 0);                        // compression method: stored
  putU16 (header, dosTime ());
  putU16 (header, dosDate ());
  putU32 (header, entry.crc);
  putU32 (header, static_cast<quint32> (data.size ()));
  putU32 (header, static_cast<quint32> (data.size ()));
  putU16 (header, static_cast<quint16> (nameBytes.size ()));
  putU16 (header, 0);                        // extra length

  m_device.write (header);
  m_device.write (nameBytes);
  m_device.write (data);

  m_entries.append (entry);
  return true;
}

bool ZipWriter::finish ()
{
  if (m_finished) {
    return true;
  }
  m_finished = true;

  quint32 cdStart = static_cast<quint32> (m_device.pos ());

  for (int i = 0; i < m_entries.size (); i++) {
    const Entry &entry = m_entries.at (i);
    QByteArray nameBytes = entry.name.toUtf8 ();

    QByteArray cd;
    putU32 (cd, 0x02014b50);                 // central directory signature
    putU16 (cd, 20);                         // version made by
    putU16 (cd, 20);                         // version needed to extract
    putU16 (cd, 0x0800);                     // general purpose flag: UTF-8 name
    putU16 (cd, 0);                          // compression method: stored
    putU16 (cd, dosTime ());
    putU16 (cd, dosDate ());
    putU32 (cd, entry.crc);
    putU32 (cd, static_cast<quint32> (entry.data.size ()));
    putU32 (cd, static_cast<quint32> (entry.data.size ()));
    putU16 (cd, static_cast<quint16> (nameBytes.size ()));
    putU16 (cd, 0);                          // extra length
    putU16 (cd, 0);                          // comment length
    putU16 (cd, 0);                          // disk number start
    putU16 (cd, 0);                          // internal attributes
    putU32 (cd, 0);                          // external attributes
    putU32 (cd, entry.offset);               // local header offset

    m_device.write (cd);
    m_device.write (nameBytes);
  }

  quint32 cdSize = static_cast<quint32> (m_device.pos ()) - cdStart;

  QByteArray eocd;
  putU32 (eocd, 0x06054b50);                 // end of central directory signature
  putU16 (eocd, 0);                          // number of this disk
  putU16 (eocd, 0);                          // disk with central directory
  putU16 (eocd, static_cast<quint16> (m_entries.size ()));
  putU16 (eocd, static_cast<quint16> (m_entries.size ()));
  putU32 (eocd, cdSize);
  putU32 (eocd, cdStart);
  putU16 (eocd, 0);                          // comment length

  m_device.write (eocd);
  return true;
}
