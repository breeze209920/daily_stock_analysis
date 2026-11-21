/* eslint-disable react-hooks/rules-of-hooks, @typescript-eslint/no-unused-vars */
import React from 'react';
import { cn } from '../../utils/cn';
import { uiText } from '../../i18n/translate';

// Space Shim
export const Space: React.FC<{ children: React.ReactNode; className?: string }> & { Compact: React.FC<{ children: React.ReactNode; className?: string }> } = ({ children, className }) => (
  <div className={cn("flex gap-2 items-center", className)}>{children}</div>
);
Space.Compact = ({ children, className }) => (
  <div className={cn("flex items-center", className)}>{children}</div>
);

// Typography Shim
export const Typography = {
  Text: ({ children, type, strong, className }: any) => {
    return (
      <span className={cn(
        type === 'secondary' ? "text-slate-400" : "text-slate-200",
        strong ? "font-bold" : "",
        className
      )}>
        {children}
      </span>
    );
  }
};

// Input Shim
export const Input: React.FC<React.InputHTMLAttributes<HTMLInputElement>> = (props) => (
  <input {...props} className={cn("flex h-8 w-full rounded-md border border-slate-700 bg-slate-900 px-3 py-1 text-sm text-slate-200 shadow-sm transition-colors file:border-0 file:bg-transparent file:text-sm file:font-medium placeholder:text-slate-500 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-indigo-500 disabled:cursor-not-allowed disabled:opacity-50", props.className)} />
);

// Table Shim
export const Table: React.FC<any> = ({ dataSource, columns, loading }) => {
  return (
    <div className="w-full overflow-auto rounded-lg border border-slate-700">
      <table className="w-full text-sm text-left text-slate-300">
        <thead className="text-xs text-slate-400 uppercase bg-slate-800/50">
          <tr>
            {columns.map((col: any, i: number) => (
              <th key={col.key || col.dataIndex || i} className="px-4 py-3 font-medium">{col.title}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {loading ? (
            <tr><td colSpan={columns.length} className="px-4 py-8 text-center text-slate-500">Loading...</td></tr>
          ) : !dataSource || dataSource.length === 0 ? (
            <tr><td colSpan={columns.length} className="px-4 py-8 text-center text-slate-500">No data</td></tr>
          ) : (
            dataSource.map((record: any, rowIndex: number) => (
              <tr key={record.id || rowIndex} className="border-t border-slate-700/50 hover:bg-slate-800/30">
                {columns.map((col: any, colIndex: number) => {
                  const val = record[col.dataIndex];
                  return (
                    <td key={colIndex} className="px-4 py-3">
                      {col.render ? col.render(val, record, rowIndex) : val}
                    </td>
                  );
                })}
              </tr>
            ))
          )}
        </tbody>
      </table>
    </div>
  );
};

// Simple Form Context
const FormContext = React.createContext<any>(null);

function bindFormField(child: React.ReactNode, form: any, name: string): React.ReactNode {
  if (!React.isValidElement(child)) return child;

  const childType = child.type as React.ElementType;
  const childProps = child.props as any;
  const fieldProps = form && name ? {
    name,
    value: form.getFieldValue(name),
    onChange: (event: any) => form.setFieldValue(name, event?.target ? event.target.value : event),
  } : {};

  if (
    childType === Input
    || childType === InputNumber
    || childType === 'input'
    || childType === 'select'
    || childType === 'textarea'
  ) {
    return React.cloneElement(child as React.ReactElement<any>, fieldProps);
  }

  // Layout-only wrappers such as Space.Compact must not receive value/onChange.
  if (childProps?.children !== undefined) {
    return React.cloneElement(child as React.ReactElement<any>, {
      children: React.Children.map(childProps.children, (nestedChild) => bindFormField(nestedChild, form, name)),
    });
  }

  return React.cloneElement(child as React.ReactElement<any>, fieldProps);
}

export const Form: React.FC<any> & { Item: React.FC<any>; useForm: () => any[]; useWatch: (name: string, form: any) => any } = ({ form, onFinish, children, className }) => {
  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (onFinish && form) {
      onFinish(form.getFieldsValue());
    }
  };
  return (
    <FormContext.Provider value={form}>
      <form
        onSubmit={handleSubmit}
        onClick={(event) => {
          const target = event.target as HTMLElement | null;
          if (target?.closest('button[type="submit"]')) {
            event.preventDefault();
            handleSubmit(event);
          }
        }}
        className={className}
      >
        {children}
      </form>
    </FormContext.Provider>
  );
};

Form.Item = ({ name, label, children, className }: any) => {
  const form = React.useContext(FormContext);
  const child = bindFormField(children, form, name);

  return (
    <div className={cn("flex flex-col gap-1.5", className)}>
      {label && <label className="text-sm font-medium text-slate-300">{label}</label>}
      {child}
    </div>
  );
};

Form.useForm = () => {
  const [, setVersion] = React.useState(0);
  const valuesRef = React.useRef<Record<string, any>>({});
  const formRef = React.useRef<any>(null);
  if (!formRef.current) {
    formRef.current = {
    getFieldValue: (name: string) => valuesRef.current[name] || '',
    getFieldsValue: () => valuesRef.current,
    setFieldValue: (name: string, value: any) => {
      valuesRef.current = { ...valuesRef.current, [name]: value };
      setVersion((v) => v + 1);
    },
    setFieldsValue: (nextValues: Record<string, any>) => {
      valuesRef.current = { ...valuesRef.current, ...(nextValues || {}) };
      setVersion((v) => v + 1);
    },
    resetFields: () => {
      valuesRef.current = {};
      setVersion((v) => v + 1);
    },
    };
  }
  return [formRef.current];
};

// InputNumber Shim
export const InputNumber: React.FC<any> = (props) => (
  <input type="number" {...props} className={cn("flex h-8 w-full rounded-md border border-slate-700 bg-slate-900 px-3 py-1 text-sm text-slate-200 shadow-sm transition-colors placeholder:text-slate-500 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-indigo-500 disabled:cursor-not-allowed disabled:opacity-50", props.className)} />
);

// Radio Shim
const RadioContext = React.createContext<any>(null);
export const Radio: React.FC<any> & { Group: React.FC<any>; Button: React.FC<any> } = ({ children, value, checked, onChange }) => {
  const ctx = React.useContext(RadioContext);
  const isChecked = ctx ? ctx.value === value : checked;
  const handleChange = () => {
    if (ctx && ctx.onChange) ctx.onChange({ target: { value } });
    if (onChange) onChange({ target: { value } });
  };
  return (
    <label className="flex items-center gap-2 cursor-pointer">
      <input type="radio" className="accent-indigo-500" checked={isChecked} onChange={handleChange} value={value} />
      <span className="text-sm text-slate-300">{children}</span>
    </label>
  );
};
Radio.Group = ({ children, value, onChange, className }) => (
  <RadioContext.Provider value={{ value, onChange }}>
    <div className={cn("flex flex-wrap gap-4", className)}>{children}</div>
  </RadioContext.Provider>
);
Radio.Button = ({ children, value }) => {
  const ctx = React.useContext(RadioContext);
  const isChecked = ctx ? ctx.value === value : false;
  const handleChange = () => {
    if (ctx && ctx.onChange) ctx.onChange({ target: { value } });
  };
  return (
    <button type="button" role="radio" aria-checked={isChecked} onClick={handleChange} className={cn("px-3 py-1 text-sm font-medium border border-slate-700 transition-colors first:rounded-l-md last:rounded-r-md -ml-[1px] first:ml-0", isChecked ? "bg-indigo-500 text-white border-indigo-500 z-10" : "bg-slate-800 text-slate-300 hover:text-slate-100")}>
      {children}
    </button>
  );
};

// Popconfirm Shim
export const Popconfirm: React.FC<any> = ({ title, onConfirm, children }) => {
  const [open, setOpen] = React.useState(false);
  const triggerRef = React.useRef<HTMLDivElement>(null);
  
  return (
    <div className="relative inline-block" ref={triggerRef}>
      <div onClick={() => setOpen(!open)}>{children}</div>
      {open && (
        <div className="absolute z-50 bottom-full left-1/2 -translate-x-1/2 mb-2 w-48 p-3 bg-slate-800 border border-slate-700 rounded-lg shadow-xl">
          <div className="text-sm text-slate-200 mb-3">{title}</div>
          <div className="flex justify-end gap-2">
            <button onClick={() => setOpen(false)} className="px-2 py-1 text-xs border border-slate-600 rounded text-slate-300 hover:bg-slate-700">{uiText('auto.components.295')}</button>
            <button onClick={(e) => { setOpen(false); if (onConfirm) onConfirm(e); }} className="px-2 py-1 text-xs bg-indigo-500 rounded text-white hover:bg-indigo-600">{uiText('auto.components.297')}</button>
          </div>
        </div>
      )}
    </div>
  );
};

// Tabs Shim
export const Tabs: React.FC<any> = ({ items, defaultActiveKey }) => {
  const [active, setActive] = React.useState(defaultActiveKey || (items?.[0]?.key));
  return (
    <div className="flex flex-col w-full">
      <div className="flex border-b border-slate-700 mb-4 overflow-x-auto">
        {items?.map((item: any) => (
          <button
            key={item.key}
            onClick={() => setActive(item.key)}
            className={cn(
              "px-4 py-2 text-sm font-medium whitespace-nowrap border-b-2 transition-colors",
              active === item.key ? "border-indigo-500 text-indigo-400" : "border-transparent text-slate-400 hover:text-slate-300"
            )}
          >
            {item.label}
          </button>
        ))}
      </div>
      <div>
        {items?.find((i: any) => i.key === active)?.children}
      </div>
    </div>
  );
};

// Upload Shim
export const Upload: React.FC<any> = ({ accept, customRequest, children }) => {
  const fileRef = React.useRef<HTMLInputElement>(null);
  return (
    <div className="inline-block" onClick={() => fileRef.current?.click()}>
      {children}
      <input
        type="file"
        ref={fileRef}
        accept={accept}
        className="hidden"
        onChange={(e) => {
          if (e.target.files && e.target.files.length > 0) {
            const file = e.target.files[0];
            if (customRequest) {
              customRequest({ file, onSuccess: () => {}, onError: () => {} });
            }
            e.target.value = '';
          }
        }}
      />
    </div>
  );
};

// Dropdown Shim
export const Dropdown: React.FC<any> = ({ menu, children, disabled }) => {
  const [open, setOpen] = React.useState(false);
  
  if (disabled) return <div className="opacity-50 pointer-events-none">{children}</div>;
  
  return (
    <div className="relative inline-block" onClick={() => setOpen(!open)} onMouseLeave={() => setOpen(false)}>
      {children}
      {open && (
        <div className="absolute z-50 top-full left-0 mt-1 min-w-[120px] bg-slate-800 border border-slate-700 rounded-lg shadow-xl py-1" onClick={(e) => e.stopPropagation()}>
          {menu?.items?.map((item: any, i: number) => {
            if (item.type === 'divider') return <div key={i} className="h-px bg-slate-700 my-1" />;
            return (
              <button
                key={item.key || i}
                onClick={() => { setOpen(false); if (item.onClick) item.onClick(); }}
                className="w-full text-left px-3 py-1.5 text-sm text-slate-300 hover:bg-slate-700"
              >
                {item.label}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
};



Form.useWatch = (name: string, form: any) => form?.getFieldValue(name);
