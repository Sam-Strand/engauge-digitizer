/******************************************************************************************************
 * Headless JSON request/response driver for automating digitization (LLM/script pipelines).           *
 * Reads a JSON request, drives the MainWindow/Document programmatically, writes a JSON response.      *
 ******************************************************************************************************/

#ifndef API_PROCESSOR_H
#define API_PROCESSOR_H

#include <QJsonObject>
#include <QString>

class MainWindow;

/// Processes a single JSON automation request against the given MainWindow.
///
/// Request schema (all coordinates are screen pixels unless noted):
/// {
///   "image": "/abs/path.png",
///   "axesRequired": 3,
///   "axes": [ {"screen":[x,y], "graph":[gx,gy], "isXOnly":false}, ... ],
///   "curves": [
///     { "name":"curve1", "kind":"line",
///       "color":[r,g,b],                                  // optional automatic filter
///       "filter":{"mode":"intensity|hue|foreground|saturation|value","low":0.0,"high":0.5},
///       "pointSeparation":25.0 }
///   ],
///   "export": "/abs/path/out.csv|tsv|xlsx",
///   "includeImage": false,
///   "includePoints": true
/// }
class ApiProcessor
{
public:
  /// Single constructor.
  ApiProcessor(MainWindow &mainWindow);
  ~ApiProcessor();

  /// Execute the request in requestFile and write the JSON response to responseFile
  /// (or only stdout when responseFile is empty). Returns 0 on success, 1 on error.
  int run(const QString &requestFile,
          const QString &responseFile);

private:
  ApiProcessor();

  int finish(QJsonObject &response,
             const QString &error,
             const QString &responseFile);

  MainWindow &m_mainWindow;
};

#endif // API_PROCESSOR_H
