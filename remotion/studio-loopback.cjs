const {Server} = require('node:net');

// Studio serves project files. Keep its development server on this computer.
const listen = Server.prototype.listen;
Server.prototype.listen = function (options, ...rest) {
  if (options && typeof options === 'object' && (options.host === '0.0.0.0' || options.host === '::')) {
    return listen.call(this, {...options, host: '127.0.0.1'}, ...rest);
  }
  return listen.call(this, options, ...rest);
};
