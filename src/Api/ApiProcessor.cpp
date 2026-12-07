/******************************************************************************************************
 * Headless JSON request/response driver for automating digitization (LLM/script pipelines).           *
 ******************************************************************************************************/

#include "ApiProcessor.h"

#include "CmdAddPointAxis.h"
#include "CmdAddPointsGraph.h"
#include "CmdMediator.h"
#include "CmdSettingsCurveList.h"
#include "ColorFilter.h"
#include "ColorFilterMode.h"
#include "ColorFilterSettings.h"
#include "Curve.h"
#include "CurveNameList.h"
#include "Document.h"
#include "DocumentAxesPointsRequired.h"
#include "DocumentModelColorFilter.h"
#include "DocumentModelSegments.h"
#include "MainWindow.h"
#include "Segment.h"
#include "SegmentFactory.h"
#include "Transformation.h"

#include <QBuffer>
#include <QColor>
#include <QCoreApplication>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QGraphicsScene>
#include <QImage>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonParseError>
#include <QPixmap>
#include <QPoint>
#include <QPointF>
#include <QStringList>
#include <QTextStream>
#include <cstdio>

namespace {

ColorFilterMode modeFromString (const QString &text, bool &ok)
{
  QString t = text.toLower ();
  ok = true;
  if (t == "foreground") return COLOR_FILTER_MODE_FOREGROUND;
  if (t == "hue")        return COLOR_FILTER_MODE_HUE;
  if (t == "intensity")  return COLOR_FILTER_MODE_INTENSITY;
  if (t == "saturation") return COLOR_FILTER_MODE_SATURATION;
  if (t == "value")      return COLOR_FILTER_MODE_VALUE;
  ok = false;
  return COLOR_FILTER_MODE_INTENSITY;
}

QString modeToString (ColorFilterMode mode)
{
  switch (mode) {
    case COLOR_FILTER_MODE_FOREGROUND: return "foreground";
    case COLOR_FILTER_MODE_HUE:        return "hue";
    case COLOR_FILTER_MODE_INTENSITY:  return "intensity";
    case COLOR_FILTER_MODE_SATURATION: return "saturation";
    case COLOR_FILTER_MODE_VALUE:      return "value";
    default:                           return "intensity";
  }
}

// Derive a reasonable color filter (normalized 0..1 range) from a target RGB color.
void filterFromColor (const QColor &color,
                      ColorFilterMode &mode,
                      double &low,
                      double &high)
{
  const double tolerance = 0.12; // ~43 degrees of hue, or ~12% of intensity

  if (!color.isValid ()) {
    mode = COLOR_FILTER_MODE_INTENSITY;
    low = 0.0;
    high = 0.5;
    return;
  }

  if (color.hsvSaturationF () < 0.20) {
    // Achromatic curve (black/gray) -> keep dark pixels
    mode = COLOR_FILTER_MODE_INTENSITY;
    low = 0.0;
    high = qMin (1.0, color.valueF () + tolerance);
  } else {
    // Colored curve -> match by hue, allow wrap-around
    mode = COLOR_FILTER_MODE_HUE;
    const double h = color.hsvHueF ();
    low = h - tolerance;
    high = h + tolerance;
    if (low < 0.0) {
      high = qMin (1.0, high - low);
      low = 0.0;
    }
    if (high > 1.0) {
      low = qMax (0.0, low - (high - 1.0));
      high = 1.0;
    }
  }
}

}

ApiProcessor::ApiProcessor (MainWindow &mainWindow) :
  m_mainWindow (mainWindow)
{
}

ApiProcessor::~ApiProcessor ()
{
}

int ApiProcessor::run (const QString &requestFile,
                       const QString &responseFile)
{
  QJsonObject response;
  response["ok"] = false;
  QJsonArray warnings;
  QJsonArray errors;

  // ---- Read request ----
  QFile reqFile (requestFile);
  if (!reqFile.open (QIODevice::ReadOnly)) {
    return finish (response,
                   QString ("Cannot open request file: %1").arg (requestFile),
                   responseFile);
  }
  QJsonParseError parseError;
  QJsonDocument reqDoc = QJsonDocument::fromJson (reqFile.readAll (), &parseError);
  reqFile.close ();

  if (parseError.error != QJsonParseError::NoError || !reqDoc.isObject ()) {
    return finish (response,
                   QString ("Invalid request JSON: %1").arg (parseError.errorString ()),
                   responseFile);
  }
  QJsonObject req = reqDoc.object ();

  // ---- 1. Import image ----
  QString imagePath = req.value ("image").toString ();
  if (imagePath.isEmpty ()) {
    return finish (response, "Missing \"image\" in request", responseFile);
  }
  imagePath = QFileInfo (imagePath).absoluteFilePath ();
  if (!QFileInfo::exists (imagePath)) {
    return finish (response,
                   QString ("Image not found: %1").arg (imagePath),
                   responseFile);
  }

  m_mainWindow.cmdFileImport (imagePath);
  QCoreApplication::processEvents ();

  CmdMediator *cmdMediator = m_mainWindow.cmdMediator ();
  if (cmdMediator == nullptr || !cmdMediator->successfulRead ()) {
    return finish (response, "Failed to import image", responseFile);
  }

  Document &document = cmdMediator->document ();
  QImage image = document.pixmap ().toImage ();
  response["imageWidth"] = image.width ();
  response["imageHeight"] = image.height ();

  // Optional plot frame [left, top, right, bottom] used to strip axis-following points
  QJsonArray frameArray = req.value ("frame").toArray ();
  int frameLeft = -1, frameTop = -1, frameRight = -1, frameBottom = -1;
  if (frameArray.size () >= 4) {
    frameLeft = frameArray.at (0).toInt ();
    frameTop = frameArray.at (1).toInt ();
    frameRight = frameArray.at (2).toInt ();
    frameBottom = frameArray.at (3).toInt ();
  }

  // ---- 2. Axis points ----
  int axesRequired = req.value ("axesRequired").toInt (3);
  DocumentAxesPointsRequired required = DOCUMENT_AXES_POINTS_REQUIRED_3;
  if (axesRequired == 2) {
    required = DOCUMENT_AXES_POINTS_REQUIRED_2;
  } else if (axesRequired == 4) {
    required = DOCUMENT_AXES_POINTS_REQUIRED_4;
  }
  document.setDocumentAxesPointsRequired (required);

  QJsonArray axes = req.value ("axes").toArray ();
  QJsonArray axesResponse;
  for (int i = 0; i < axes.size (); i++) {

    QJsonObject axis = axes.at (i).toObject ();
    QJsonArray scr = axis.value ("screen").toArray ();
    QJsonArray grf = axis.value ("graph").toArray ();
    if (scr.size () < 2 || grf.size () < 2) {
      errors.append (QString ("Axis %1: missing screen/graph coordinates").arg (i));
      continue;
    }

    QPointF posScreen (scr.at (0).toDouble (), scr.at (1).toDouble ());
    QPointF posGraph (grf.at (0).toDouble (), grf.at (1).toDouble ());
    bool isXOnly = axis.value ("isXOnly").toBool (false);

    bool isError = false;
    QString errorMessage;
    document.checkAddPointAxis (posScreen, posGraph, isError, errorMessage, isXOnly);
    if (isError) {
      errors.append (QString ("Axis %1: %2").arg (i).arg (errorMessage));
      continue;
    }

    int nextOrdinal = document.nextOrdinalForCurve (AXIS_CURVE_NAME);
    cmdMediator->push (new CmdAddPointAxis (m_mainWindow,
                                            document,
                                            posScreen,
                                            posGraph,
                                            nextOrdinal,
                                            isXOnly));

    QJsonObject axisResponse;
    axisResponse["screen"] = scr;
    axisResponse["graph"] = grf;
    axesResponse.append (axisResponse);
  }
  response["axes"] = axesResponse;
  QCoreApplication::processEvents ();

  // ---- 3. Curves ----
  QJsonArray curves = req.value ("curves").toArray ();
  QStringList curveNames;
  for (int i = 0; i < curves.size (); i++) {
    QString name = curves.at (i).toObject ().value ("name").toString ();
    if (!name.isEmpty () && !curveNames.contains (name)) {
      curveNames << name;
    }
  }

  // ---- 3. Replace curve list first, so the color filter model (built fresh from
  //         the curves) contains every requested curve name ----
  if (!curveNames.isEmpty ()) {
    CurveNameList curveNameList;
    for (int i = 0; i < curveNames.size (); i++) {
      curveNameList.insertRow (i, curveNames.at (i), QString (), 0);
    }
    cmdMediator->push (new CmdSettingsCurveList (m_mainWindow, document, curveNameList));
    QCoreApplication::processEvents ();
  }

  // ---- 4. Color filters (all curves now exist) ----
  DocumentModelColorFilter colorFilterModel = document.modelColorFilter ();
  for (int i = 0; i < curves.size (); i++) {
    QJsonObject curve = curves.at (i).toObject ();
    QString name = curve.value ("name").toString ();
    if (name.isEmpty ()) {
      continue;
    }

    ColorFilterMode mode = COLOR_FILTER_MODE_INTENSITY;
    double low = 0.0;
    double high = 0.5;

    QJsonObject filter = curve.value ("filter").toObject ();
    if (!filter.isEmpty ()) {
      bool ok = false;
      mode = modeFromString (filter.value ("mode").toString ("intensity"), ok);
      if (!ok) {
        warnings.append (QString ("Curve %1: unknown filter mode, using intensity").arg (name));
      }
      low = filter.value ("low").toDouble (0.0);
      high = filter.value ("high").toDouble (0.5);
    } else if (curve.contains ("color")) {
      QJsonArray rgb = curve.value ("color").toArray ();
      if (rgb.size () >= 3) {
        filterFromColor (QColor (rgb.at (0).toInt (), rgb.at (1).toInt (), rgb.at (2).toInt ()),
                         mode, low, high);
      }
    }

    colorFilterModel.setColorFilterMode (name, mode);
    colorFilterModel.setLow (name, low);
    colorFilterModel.setHigh (name, high);
  }
  document.setModelColorFilter (colorFilterModel);

  // ---- 5. Automatic point detection per curve ----
  QJsonArray curvesResponse;
  for (int i = 0; i < curves.size (); i++) {

    QJsonObject curve = curves.at (i).toObject ();
    QString name = curve.value ("name").toString ();
    if (name.isEmpty ()) {
      continue;
    }

    ColorFilterMode mode = colorFilterModel.colorFilterMode (name);
    const ColorFilterSettings settings = colorFilterModel.colorFilterSettings (name);
    double low = settings.low ();
    double high = settings.high ();

    QJsonObject curveResponse;
    curveResponse["name"] = name;
    curveResponse["mode"] = modeToString (mode);
    curveResponse["low"] = low;
    curveResponse["high"] = high;

    QString kind = curve.value ("kind").toString ("line");
    QList<QPoint> points;

    if (kind != "none") {

      double pointSeparation = curve.value ("pointSeparation").toDouble (0.0);

      QImage original = document.pixmap ().toImage ().convertToFormat (QImage::Format_RGB32);
      if (!original.isNull ()) {

        ColorFilter colorFilter;
        QRgb background = colorFilter.marginColor (&original);
        QImage filteredImage (original.width (), original.height (), QImage::Format_RGB32);
        colorFilter.filterImage (original, filteredImage, mode, low, high, background);

        DocumentModelSegments modelSegments = document.modelSegments ();
        if (pointSeparation > 0.0) {
          modelSegments.setPointSeparation (pointSeparation);
        }

        QGraphicsScene scene;
        SegmentFactory segmentFactory (scene, false);
        QList<Segment*> segments;
        segmentFactory.makeSegments (filteredImage, modelSegments, segments, false);
        points = segmentFactory.fillPoints (modelSegments, segments);
        segmentFactory.clearSegments (segments);

        // Strip points that lie on the plot frame / axis lines. In monochrome charts
        // the segment fill often follows the axis instead of the curve; this removes
        // those artefact points. The frame comes from the request (detected upstream).
        double removeNearEdges = curve.value ("removeNearEdges").toDouble (0.0);
        if (removeNearEdges <= 0.0) {
          removeNearEdges = req.value ("removeNearEdges").toDouble (0.0);
        }
        if (removeNearEdges > 0.0) {
          const int l = (frameLeft >= 0 ? frameLeft : 0);
          const int t = (frameTop >= 0 ? frameTop : 0);
          const int r = (frameRight >= 0 ? frameRight : original.width () - 1);
          const int b = (frameBottom >= 0 ? frameBottom : original.height () - 1);
          QList<QPoint> kept;
          for (int p = 0; p < points.size (); p++) {
            const QPoint &pt = points.at (p);
            bool nearEdge = (qAbs (pt.x () - l) <= removeNearEdges) ||
                            (qAbs (pt.y () - t) <= removeNearEdges) ||
                            (qAbs (pt.x () - r) <= removeNearEdges) ||
                            (qAbs (pt.y () - b) <= removeNearEdges);
            if (!nearEdge) {
              kept << pt;
            }
          }
          points = kept;
        }

        if (points.isEmpty ()) {
          warnings.append (QString ("Curve %1: segment fill produced no points (adjust filter)").arg (name));
        }
      }
    }

    // Manual points (screen pixels) supplied by an LLM/verifier/guide to repair a line.
    // Applied for every curve, including kind="none" (structure-guided digitization).
    QJsonArray manualPoints = curve.value ("addPointsScreen").toArray ();
    for (int m = 0; m < manualPoints.size (); m++) {
      QJsonArray xy = manualPoints.at (m).toArray ();
      if (xy.size () >= 2) {
        points << QPoint (qRound (xy.at (0).toDouble ()), qRound (xy.at (1).toDouble ()));
      }
    }

    if ((curve.value ("includePoints").toBool (false) ||
         req.value ("includePoints").toBool (false)) && !points.isEmpty ()) {
      QJsonArray ps;
      for (int p = 0; p < points.size (); p++) {
        QJsonArray xy;
        xy.append (points.at (p).x ());
        xy.append (points.at (p).y ());
        ps.append (xy);
      }
      curveResponse["pointsScreen"] = ps;
    }

    if (!points.isEmpty ()) {
      QList<double> ordinals;
      for (int p = 0; p < points.size (); p++) {
        ordinals << double (p);
      }
      cmdMediator->push (new CmdAddPointsGraph (m_mainWindow,
                                                document,
                                                name,
                                                points,
                                                ordinals));
      QCoreApplication::processEvents ();
    }

    curveResponse["points"] = document.curvesGraphsNumPoints (name);
    curvesResponse.append (curveResponse);
  }
  response["curves"] = curvesResponse;

  // ---- 5. Export ----
  QString exportPath = req.value ("export").toString ();
  if (!exportPath.isEmpty ()) {
    exportPath = QFileInfo (exportPath).absoluteFilePath ();
    QDir ().mkpath (QFileInfo (exportPath).absolutePath ());
    m_mainWindow.cmdFileExport (exportPath);
    response["exported"] = exportPath;
  }

  // ---- 5b. Save the Engauge document (.dig) ----
  QString saveDig = req.value ("saveDig").toString ();
  if (!saveDig.isEmpty ()) {
    saveDig = QFileInfo (saveDig).absoluteFilePath ();
    QDir ().mkpath (QFileInfo (saveDig).absolutePath ());
    if (m_mainWindow.cmdFileSaveDig (saveDig)) {
      response["dig"] = saveDig;
    } else {
      errors.append (QString ("Failed to save .dig file: %1").arg (saveDig));
    }
  }

  // ---- 6. Optional outputs ----
  if (req.value ("includeImage").toBool (false) && !image.isNull ()) {
    QByteArray png;
    QBuffer buffer (&png);
    buffer.open (QIODevice::WriteOnly);
    image.save (&buffer, "PNG");
    response["imagePngBase64"] = QString::fromLatin1 (png.toBase64 ());
  }

  if (!warnings.isEmpty ()) {
    response["warnings"] = warnings;
  }
  if (!errors.isEmpty ()) {
    response["errors"] = errors;
  }

  response["ok"] = (errors.isEmpty ());
  return finish (response, QString (), responseFile);
}

int ApiProcessor::finish (QJsonObject &response,
                          const QString &error,
                          const QString &responseFile)
{
  if (!error.isEmpty ()) {
    response["ok"] = false;
    response["error"] = error;
  }

  QJsonDocument out (response);
  QByteArray data = out.toJson (QJsonDocument::Indented);

  if (!responseFile.isEmpty ()) {
    QDir ().mkpath (QFileInfo (responseFile).absolutePath ());
    QFile file (responseFile);
    if (file.open (QIODevice::WriteOnly)) {
      file.write (data);
      file.close ();
    }
  }

  // Always echo to stdout so a Python subprocess can capture the result
  std::fwrite (data.constData (), 1, size_t (data.size ()), stdout);
  std::fputc ('\n', stdout);
  std::fflush (stdout);

  return error.isEmpty () ? 0 : 1;
}
