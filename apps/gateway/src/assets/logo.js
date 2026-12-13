/* Logo SOLOB+ en SVG vectoriel (tracés réels, stroke + linecap round) — animable via stroke-dashoffset */
(function(){
  var P = window.LOGO_PATHS;
  var V = {
    dark:  {d:'#1FA36F', t:'#FAF8F5', r:'#E0A526', w:'#FAF8F5', p:'#E0A526'},
    light: {d:'#0E5E3D', t:'#0F172A', r:'#E0A526', w:'#0F172A', p:'#E0A526'}
  };
  function vars(v){ var c=V[v]||V.dark; return '--c-d:'+c.d+';--c-t:'+c.t+';--c-r:'+c.r+';--c-w:'+c.w+';--c-p:'+c.p; }
  var SW = 65.88;
  function strokes(){
    return '<g class="lg-letters" fill="none" stroke-width="'+SW+'" stroke-linecap="round" stroke-linejoin="round">'+
      '<path class="lg-d" pathLength="1" d="'+P.delta+'"/>'+
      '<path class="lg-t" pathLength="1" d="'+P.thetaOval+'"/>'+
      '<path class="lg-tb" pathLength="1" d="'+P.thetaBar+'"/>'+
      '<path class="lg-r" pathLength="1" d="'+P.rho+'"/></g>';
  }
  function word(){
    return '<g class="lg-w">'+P.word.map(function(d){return '<path d="'+d+'"/>';}).join('')+'</g>'+
           '<g class="lg-p"><path d="'+P.plus+'"/></g>';
  }
  /* logo complet (lettres + SOLOB+) */
  window.logoFull = function(o){ o=o||{};
    return '<svg class="logo-svg '+(o.cls||'')+'" style="'+vars(o.variant)+'" viewBox="400 520 1600 1400" role="img" aria-label="SOLOB+">'+strokes()+word()+'</svg>'; };
  /* symbole seul (δ θ ρ) */
  window.logoMark = function(o){ o=o||{};
    return '<svg class="logo-svg mark '+(o.cls||'')+'" style="'+vars(o.variant)+'" viewBox="420 530 1580 1000" role="img" aria-label="SOLOB+">'+strokes()+'</svg>'; };
})();
