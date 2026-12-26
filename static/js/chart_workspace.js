"use strict";

(function () {
  function createChartWorkspaceState(initial) {
    const state = Object.assign(
      {
        symbol: "NIFTY",
        timeframe: "30m",
        indicators: [],
        drawings: [],
        layout: "single",
        zoom: 1.0,
        panOffset: 0,
      },
      initial || {}
    );
    const undoStack = [];
    const redoStack = [];

    function addDrawing(drawing) {
      undoStack.push(JSON.stringify(state.drawings));
      redoStack.length = 0;
      state.drawings.push(drawing);
    }

    function undo() {
      if (!undoStack.length) return false;
      redoStack.push(JSON.stringify(state.drawings));
      state.drawings = JSON.parse(undoStack.pop());
      return true;
    }

    function redo() {
      if (!redoStack.length) return false;
      undoStack.push(JSON.stringify(state.drawings));
      state.drawings = JSON.parse(redoStack.pop());
      return true;
    }

    function setZoom(nextZoom) {
      state.zoom = Math.max(0.5, Math.min(5.0, Number(nextZoom) || 1.0));
      return state.zoom;
    }

    function serialize() {
      return JSON.stringify(state);
    }

    return {
      state,
      addDrawing,
      undo,
      redo,
      setZoom,
      serialize,
    };
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { createChartWorkspaceState };
  }
  if (typeof window !== "undefined") {
    window.createChartWorkspaceState = createChartWorkspaceState;
  }
})();
