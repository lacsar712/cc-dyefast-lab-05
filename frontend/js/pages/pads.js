/* 色牢度染厂台 · pads */
(function () {
  DF.bindPage({
    active: 'pads',
    apiBase: '/api/pads',
    preferredKeys: ['id', 'run_no', 'lot_no', 'recipe_no', 'speed_mpm', 'status', 'recipe_status', 'lock_state', 'lock_no', 'note'],
    formMap: {
      speed_mpm: (v) => Number(v),
    },
  });
})();
