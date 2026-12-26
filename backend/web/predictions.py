"""Prediction, accuracy, digest, and prediction-report route registration."""

from flask import Blueprint

ROUTES = (
    ("/api/stocks/<symbol>/prediction", ("GET",), "api_prediction"),
    ("/api/stocks/<symbol>/narrative", ("GET",), "api_stock_narrative"),
    ("/api/predictions", ("GET",), "api_predictions"),
    ("/api/prediction-accuracy", ("GET",), "api_prediction_accuracy"),
    ("/api/stocks/<symbol>/model-accuracy", ("GET",), "api_symbol_model_accuracy"),
    ("/api/stocks/<symbol>/interval-calibration", ("GET",), "api_symbol_interval_calibration"),
    ("/api/model-accuracy", ("GET",), "api_model_accuracy"),
    ("/api/earnings-coverage", ("GET",), "api_earnings_coverage"),
    ("/api/interval-calibration", ("GET",), "api_interval_calibration"),
    ("/api/earnings-reactions", ("GET",), "api_earnings_reactions"),
    ("/api/relative-accuracy", ("GET",), "api_relative_accuracy"),
    ("/api/prediction-accuracy/backfill", ("POST",), "api_prediction_backfill"),
    ("/api/digest", ("GET",), "api_digest"),
    ("/api/digests/snapshot", ("POST",), "api_digest_snapshot"),
    ("/api/digests/snapshots", ("GET",), "api_digest_snapshots"),
    ("/api/digests/compare", ("GET",), "api_digest_compare"),
    ("/api/reports/predictions.csv", ("GET",), "report_predictions"),
    ("/api/reports/model-accuracy.csv", ("GET",), "report_model_accuracy"),
    ("/api/reports/relative-accuracy.csv", ("GET",), "report_relative_accuracy"),
    ("/api/reports/earnings-coverage.csv", ("GET",), "report_earnings_coverage"),
    ("/api/stocks/<symbol>/prediction-history", ("GET",), "api_prediction_history"),
    ("/api/prediction-accuracy/maturing", ("GET",), "api_maturing"),
)


def create_predictions_blueprint(handlers):
    bp = Blueprint("predictions", __name__)
    for rule, methods, name in ROUTES:
        handler = handlers[name]

        def endpoint(*args, _handler=handler, **kwargs):
            return _handler(*args, **kwargs)

        endpoint.__name__ = name
        endpoint.__module__ = __name__
        bp.add_url_rule(rule, endpoint=name, view_func=endpoint, methods=list(methods))
    return bp

